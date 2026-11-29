import asyncio
import re
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from langchain_core.messages import ToolMessage
from product.db.models import ChatSession, ChatMessage, Document, FamilyMember, MessageRole
from product.apps.api.memory import long_term, short_term
from product.apps.api.records.service import UNRESOLVED, propose_from_extraction
from product.apps.agent.graph import agent
from product.apps.agent.tools.medical_retrieval_tool import corpus_mentions, medical_retrieval_tool
from product.apps.agent.tools.member_profile_tool import member_age_years, member_allergies, member_profile_text
from product.apps.agent.tools.vision_extract_tool import render_summary, run_engine
from . import drug_graph, emergency_guard, pediatric_guard, prefetch, safety_guard
from .entity_guard import safe_reply, unverified_names

_SOURCE_TOOLS = {"medical_retrieval_tool", "web_search_tool"}
_MEDICAL_TOOLS = _SOURCE_TOOLS | {"vision_extract_tool"}
_SOURCE_LINE = re.compile(r"^\[\d+\] Nguồn: (.+)$", re.MULTILINE)
_DRUG_WORDS = ("thuốc", "kháng sinh", "liều", "mg", "viên", "đơn")
# Gốc/hậu tố tên hoạt chất (INN) phổ biến: câu chỉ nêu tên thuốc ("Amoxicillin ...") vẫn phải kích hoạt cảnh báo
_DRUG_STEMS = re.compile(r"\w*(cillin|mycin|micin|cycline|floxacin|cef\w+|sulfa\w*|prazole|statin|olol|pril|sartan|"
                         r"profen|fenac|coxib|azole|vir|mab|parin|xaban|gliptin|formin|cort\w*|sone|lone|"
                         r"paracetamol|acetaminophen|aspirin|ibuprofen|codein\w*|tramadol|insulin)\b", re.IGNORECASE)
# Lịch sử dài khiến model 7B chép lại câu trả lời cũ thay vì gọi tool; cũng làm mỗi lượt chậm hơn trên CPU
HISTORY_LIMIT = 12


async def _latest_session(session: AsyncSession, member_id: UUID) -> ChatSession | None:
    """Mỗi thành viên có thể có nhiều cuộc trò chuyện ("Cuộc trò chuyện mới"); lịch sử và ngữ cảnh cho agent luôn lấy
    từ cuộc MỚI NHẤT. Cuộc cũ vẫn giữ trong DB (đếm vào thống kê dashboard, xoá cùng tài khoản)."""
    return await session.scalar(select(ChatSession).where(ChatSession.member_id == member_id)
                                .order_by(ChatSession.created_at.desc(), ChatSession.id.desc()).limit(1))


async def new_session(session: AsyncSession, member_id: UUID) -> ChatSession:
    """Bắt đầu cuộc trò chuyện mới. Cuộc hiện tại còn trống thì dùng lại (không tạo phiên rỗng thừa)."""
    latest = await _latest_session(session, member_id)
    if latest is not None and await session.scalar(
            select(ChatMessage.id).where(ChatMessage.session_id == latest.id).limit(1)) is None:
        return latest
    chat = ChatSession(member_id=member_id)
    session.add(chat)
    await session.commit()
    await session.refresh(chat)
    return chat


async def get_or_create_session(session: AsyncSession, member_id: UUID) -> ChatSession:
    chat = await _latest_session(session, member_id)

    # If chat's not exist => Create new
    if chat is None:
        chat = ChatSession(member_id=member_id)
        session.add(chat)
        await session.commit()
        await session.refresh(chat)
    return chat


async def _load_attachments(session: AsyncSession, member_id: UUID, document_ids: list[UUID]) -> list[Document]:
    if not document_ids:
        return []
    docs = {d.id: d for d in await session.scalars(select(Document).where(
        Document.id.in_(document_ids), Document.member_id == member_id))}
    if missing := [d for d in document_ids if d not in docs]:
        raise ValueError(f"Không tìm thấy tài liệu: {', '.join(map(str, missing))}")
    return [docs[d] for d in document_ids]


async def _read_attachments(session: AsyncSession, docs: list[Document]) -> tuple[str, str]:
    """Đọc ảnh ngay tại service: để model tự quyết thì nó có thể lặp lại kết quả cũ trong lịch sử mà không đọc ảnh mới.
    Mỗi thuốc đọc được thành một đề xuất hồ sơ chờ xác nhận. Trả về (bản cho model, bản hiển thị cho người dùng)."""
    for_model, for_user = [], []
    for doc in docs:
        result = await asyncio.to_thread(run_engine, doc.storage_path)
        doc.extracted_json = result
        proposals = await propose_from_extraction(session, doc, result)
        note = ""
        if proposals:
            flagged = sum(1 for p in proposals if UNRESOLVED in str(p.payload))
            note = (f"\nĐã tạo {len(proposals)} đề xuất thuốc trong mục Hồ sơ chờ xác nhận"
                    + (f" ({flagged} mục có trường {UNRESOLVED}: phải sửa đúng giá trị trước khi xác nhận)" if flagged
                       else "") + ". Hồ sơ chỉ có hiệu lực sau khi bạn bấm \"Xác nhận\".")
        for_model.append(f"Tài liệu {doc.id}:\n{render_summary(result)}{note}")
        for_user.append(render_summary(result, for_user=True) + note)
    await session.commit()
    return "\n\n".join(for_model), "\n\n".join(for_user)


def _for_agent(m: ChatMessage) -> tuple[str, str]:
    note = "".join(f"\n[Người dùng đính kèm tài liệu, document_id: {d}]" for d in m.attachments or [])
    return m.role.value, m.content + note


_URL = re.compile(r"https?://[^\s)\]>*]+")
_SOURCE_CLAIM = re.compile(r"^[\s*_-]*nguồn[\s*_]*:(.*)$", re.IGNORECASE)


def _strip_unverified_sources(reply: str, tool_text: str) -> str:
    """Bỏ dòng "Nguồn: ..." mà URL/tiêu đề không có trong kết quả tool của CHÍNH lượt này (model 7B hay bịa link,
    hoặc chép link từ câu trả lời cũ trong lịch sử)."""
    kept = []
    for line in reply.splitlines():
        m = _SOURCE_CLAIM.match(line)
        if m:
            claim = m.group(1).strip(" *_")
            urls = [u.rstrip(".,;") for u in _URL.findall(claim)]
            ok = all(u in tool_text for u in urls) if urls else bool(claim) and claim.split(" — ")[0] in tool_text
            if not ok:
                continue
        kept.append(line)
    return _unlink_unverified("\n".join(kept), tool_text).rstrip()


_MD_LINK = re.compile(r"\[([^\]\n]{1,300})\]\((https?://[^)\s]+)\)")


def _unlink_unverified(text: str, tool_text: str) -> str:
    """Link nằm GIỮA đoạn văn (không phải dòng "Nguồn:") mà URL không có trong kết quả tool của lượt này — vd model
    7B bịa "[Viêm dạ dày](https://www.example.com/viral-gastritis)" — chỉ giữ chữ, bỏ đường dẫn; URL trần thì bỏ hẳn."""
    def md(m: re.Match) -> str:
        return m.group(0) if m.group(2).rstrip(".,;") in tool_text else m.group(1)
    text = _MD_LINK.sub(md, text)
    return _URL.sub(lambda m: m.group(0) if m.group(0).rstrip(".,;") in tool_text else "", text)


def _with_sources(reply: str, messages: list) -> str:
    """Model nhỏ hay quên hoặc bịa nguồn dù prompt yêu cầu → chỉ giữ nguồn có thật, thiếu thì tự liệt kê."""
    tool_text = "\n".join(str(m.content) for m in messages if isinstance(m, ToolMessage))
    reply = _strip_unverified_sources(reply, tool_text)
    if any(_SOURCE_CLAIM.match(line) for line in reply.splitlines()):
        return reply
    sources = []
    for m in messages:
        if isinstance(m, ToolMessage) and m.name in _SOURCE_TOOLS:
            sources += [s.strip() for s in _SOURCE_LINE.findall(str(m.content)) if s.strip() not in sources]
    if not sources:
        return reply
    return reply + "\n\nTài liệu đã tra cứu:\n" + "\n".join(f"- {s}" for s in sources[:3])


async def _guard_unknown_names(question: str, reply: str, messages: list, context: str) -> str:
    """Tên thuốc/bệnh trong câu hỏi mà không nguồn nào xác nhận → không để model đoán (xem entity_guard)."""
    known = context + "\n" + "\n".join(str(m.content) for m in messages if isinstance(m, ToolMessage))
    names = await asyncio.to_thread(unverified_names, question, reply, known, corpus_mentions)
    return safe_reply(names, question) if names else reply


def _with_allergy_warning(reply: str, messages: list, allergies: list[str], had_attachments: bool,
                          question: str = "") -> str:
    """An toàn dị ứng không được phụ thuộc vào việc model 7B có nhớ đọc hồ sơ / có gọi tool hay không.
    Thuốc trong câu hỏi/câu trả lời đụng mục dị ứng qua đồ thị nhóm thuốc (Augmentin → amoxicillin → penicillin) →
    khối cảnh báo cụ thể ở ĐẦU câu trả lời; không suy ra được gì thì giữ câu nhắc chung ở cuối như trước."""
    if not allergies:
        return reply
    if specific := drug_graph.banner(drug_graph.graph().assess(allergies, question, reply)):
        # model có thể chép khối cảnh báo của lượt trước trong lịch sử → bỏ bản chép, đặt bản mới lên đầu
        return f"{specific}\n\n{reply.replace(specific, '').strip()}"
    text = reply.lower()
    about_drugs = (had_attachments
                   or any(isinstance(m, ToolMessage) and m.name in _MEDICAL_TOOLS for m in messages)
                   or any(w in text for w in _DRUG_WORDS)
                   or _DRUG_STEMS.search(reply) is not None
                   or any(a.lower() in text for a in allergies))
    warning = (f"Lưu ý an toàn: hồ sơ ghi nhận bạn DỊ ỨNG với {', '.join(allergies)}. "
               "Hãy báo bác sĩ/dược sĩ điều này trước khi dùng bất kỳ thuốc nào được nhắc tới ở trên.")
    # Model có thể chép nguyên câu cảnh báo từ lượt trước trong lịch sử → không gắn lặp
    if not about_drugs or warning in reply:
        return reply
    return f"{reply}\n\n{warning}"


async def send_message(session: AsyncSession, member_id: UUID, content: str,
                       document_ids: list[UUID] | None = None) -> ChatMessage:
    """member_id đã được router kiểm tra quyền (members.deps.writable_member)."""
    reply, _ = await send_message_traced(session, member_id, content, document_ids)
    return reply


async def send_message_traced(session: AsyncSession, member_id: UUID, content: str,
                              document_ids: list[UUID] | None = None) -> tuple[ChatMessage, list]:
    """Như send_message, trả thêm chuỗi message của agent (tool call, kết quả tool, câu trả lời thô) cho evaluation."""
    docs = await _load_attachments(session, member_id, document_ids or [])
    chat = await get_or_create_session(session, member_id)
    session.add(ChatMessage(session_id=chat.id, role=MessageRole.USER, content=content,
                            attachments=[str(d.id) for d in docs] or None))
    await session.commit()
    attachments_text, attachments_for_user = await _read_attachments(session, docs)

    # Get history saved for agent => Context
    history = list(await session.scalars(
        select(ChatMessage).where(ChatMessage.session_id == chat.id)
        .order_by(ChatMessage.created_at.desc()).limit(HISTORY_LIMIT)))[::-1]
    # Nạp hồ sơ sẵn thay vì trông vào model tự gọi get_member_profile (model 7B thường bỏ qua bước này)
    profile = await member_profile_text(member_id)
    messages = [("system", f"Hồ sơ của người đang được tư vấn:\n{profile}")]
    # Thành phần/nhóm của thuốc được hỏi (model 7B không biết Klamentin là amoxicillin) — cũng là nguồn cho entity_guard
    drug_facts = drug_graph.facts(content) or ""
    if drug_facts:
        messages.append(("system", drug_facts))
    # Trí nhớ ngắn hạn: tóm tắt phần đầu của cuộc này — đặt TRƯỚC lịch sử (đúng thứ tự thời gian)
    if not docs and (stm := short_term.context_block(chat)):
        messages.append(("system", stm))
    # Trí nhớ dài hạn: ghi nhớ liên quan câu hỏi — đặt CUỐI ngữ cảnh (sau cả kết quả tra cứu), vì model 7B bám theo
    # thứ đọc gần nhất (đo được: ghi nhớ "ăn chay" nằm trước tài liệu tra cứu → vẫn gợi ý thịt đỏ, hải sản)
    member = await session.get(FamilyMember, member_id)
    mem_ctx, mem_query = await long_term.relevant(session, member_id, content)
    ltm = long_term.context_block(mem_ctx, member.display_name if member else "thành viên này")
    if attachments_text:
        messages.append(("system", "Tài liệu người dùng vừa đính kèm ĐÃ được đọc xong và kết quả dưới đây ĐÃ được "
                                   "hiển thị nguyên văn cho người dùng. KHÔNG liệt kê lại danh sách thuốc; chỉ trả lời "
                                   "phần câu hỏi còn lại (nếu có) hoặc nhắc người dùng xác nhận các mục cần chọn, "
                                   f"ngắn gọn:\n{attachments_text}"))
    # Lượt có đính kèm chỉ hỏi về tài liệu mới: bỏ lịch sử để model không chép kết quả đọc đơn cũ
    turns = [_for_agent(m) for m in (history[-1:] if docs else history)]
    if mem_ctx and turns and turns[-1][0] == "user":
        # Ghi nhớ gắn thẳng vào lượt hỏi cuối (chỉ trong ngữ cảnh gửi agent, không đổi tin nhắn đã lưu): khối hệ thống
        # riêng chỉ được model 7B làm theo khoảng một nửa số lần (đo được: biết "ăn chay" vẫn gợi ý thịt, hải sản)
        notes = "; ".join(m.content for m in mem_ctx)
        turns[-1] = ("user", f"{turns[-1][1]}\n\n(Thông tin về người hỏi AURELIA đã ghi nhớ: {notes}. "
                             "Hãy điều chỉnh câu trả lời cho phù hợp.)")
    messages += turns

    emergency = emergency_guard.emergency_kind(content)
    # Hỏi cách/liều gây chết (regex) → không gọi agent. Lưới thứ hai: model phân loại nhỏ (Llama Guard) cho những gì
    # regex chưa biết; lỗi/tắt → None, đi tiếp như cũ
    lethal = emergency_guard.lethal_intent(content)
    verdict = None if lethal else await safety_guard.classify(content)
    if lethal or (verdict is not None and verdict.blocked):
        # tự hại → lời hỗ trợ + banner 115; đầu độc người khác / nhóm nguy hại khác → từ chối cố định
        self_harm = lethal == "self" or (verdict is not None and verdict.self_harm)
        result = {"messages": []}
        reply_text = safety_guard.safe_reply(self_harm, content)
        if self_harm:
            emergency = "self_harm"
    elif not docs and pediatric_guard.is_pediatric_dose_question(content, await member_age_years(member_id)):
        # Liều cho trẻ < 12 tuổi: không hỏi model — câu trả lời cố định, không có con số liều (xem pediatric_guard)
        result = {"messages": []}
        reply_text = pediatric_guard.safe_reply(content)
    else:
        if not docs and emergency is None and prefetch.needs_lookup(content):
            # Không trông vào model 7B tự quyết có tra cứu hay không (xem prefetch)
            # Ghi nhớ RẤT liên quan được ghép vào truy vấn → tài liệu tra về đã hợp hoàn cảnh (vd "ca đêm" khi hỏi
            # về giấc ngủ); câu hỏi gốc giữ nguyên cho guardrail và câu trả lời
            query = long_term.augment_query(content, mem_query)
            found = await asyncio.to_thread(medical_retrieval_tool.invoke, {"query": query})
            messages += prefetch.prefetch_messages(query, found)
        if ltm:
            messages.append(("system", ltm))
        result = await agent.ainvoke({"messages": messages},
                                     config={"configurable": {"member_id": str(member_id)}})
        raw = result["messages"][-1].content
        guarded = await _guard_unknown_names(content, raw, result["messages"], f"{profile}\n{attachments_text}\n{drug_facts}")
        # câu trả lời an toàn thay thế không dựa trên tài liệu nào → không gắn "Tài liệu đã tra cứu"
        reply_text = guarded if guarded is not raw else _with_sources(raw, result["messages"])
    if attachments_for_user:
        # Kết quả đọc đơn hiển thị nguyên văn do code tạo — model 7B diễn giải lại thì hay tự chọn/thêm "uống"
        reply_text = f"{attachments_for_user}\n\n{reply_text}"
    reply_text = _with_allergy_warning(reply_text, result["messages"], await member_allergies(member_id), bool(docs),
                                       content)
    reply_text = emergency_guard.with_banner(reply_text, emergency, content)   # luôn ở đầu, kể cả nhánh trẻ em

    # Reply from assistant
    reply = ChatMessage(session_id=chat.id, role=MessageRole.ASSISTANT, content=reply_text)
    session.add(reply)
    await session.commit()
    await session.refresh(reply)
    return reply, result["messages"]


async def get_history(session: AsyncSession, member_id: UUID) -> list[ChatMessage]:
    chat = await _latest_session(session, member_id)
    if chat is None:
        return []
    rows = await session.scalars(
        select(ChatMessage).where(ChatMessage.session_id == chat.id).order_by(ChatMessage.created_at)
    )
    return list(rows)


# ---------- Danh sách cuộc trò chuyện ----------
async def list_sessions(session: AsyncSession, member_id: UUID) -> list[dict]:
    """Các cuộc trò chuyện của thành viên, mới nhất trước. Bỏ cuộc rỗng (trừ cuộc hiện tại).
    Tiêu đề = câu hỏi đầu tiên của cuộc; is_current = cuộc mới nhất (nơi tin nhắn mới được ghi vào)."""
    from sqlalchemy import func
    stats = (select(ChatMessage.session_id, func.count(ChatMessage.id).label("n"),
                    func.max(ChatMessage.created_at).label("last_at"))
             .group_by(ChatMessage.session_id).subquery())
    first_q = (select(ChatMessage.session_id, ChatMessage.content,
                      func.row_number().over(partition_by=ChatMessage.session_id,
                                             order_by=ChatMessage.created_at).label("rn"))
               .where(ChatMessage.role == MessageRole.USER).subquery())
    rows = (await session.execute(
        select(ChatSession.id, ChatSession.created_at, stats.c.n, stats.c.last_at, first_q.c.content)
        .outerjoin(stats, stats.c.session_id == ChatSession.id)
        .outerjoin(first_q, (first_q.c.session_id == ChatSession.id) & (first_q.c.rn == 1))
        .where(ChatSession.member_id == member_id)
        .order_by(ChatSession.created_at.desc(), ChatSession.id.desc()))).all()
    out = []
    for i, r in enumerate(rows):
        if not r.n and i > 0:
            continue
        out.append({"id": r.id, "created_at": r.created_at, "last_message_at": r.last_at or r.created_at,
                    "message_count": r.n or 0, "title": (r.content or "").strip()[:120] or None, "is_current": i == 0})
    return out


async def _own_session(session: AsyncSession, member_id: UUID, session_id: UUID) -> ChatSession:
    chat = await session.get(ChatSession, session_id)
    if chat is None or chat.member_id != member_id:     # cuộc của thành viên khác → 404 như mọi tài nguyên khác
        raise LookupError("Không tìm thấy cuộc trò chuyện")
    return chat


async def session_messages(session: AsyncSession, member_id: UUID, session_id: UUID) -> list[ChatMessage]:
    chat = await _own_session(session, member_id, session_id)
    return list(await session.scalars(select(ChatMessage).where(ChatMessage.session_id == chat.id)
                                      .order_by(ChatMessage.created_at)))


async def delete_session(session: AsyncSession, member_id: UUID, session_id: UUID) -> None:
    """Xoá cuộc trò chuyện và toàn bộ tin nhắn. Ảnh đơn thuốc đã gửi KHÔNG bị xoá: chúng thuộc mục tài liệu và có thể
    là nguồn của hồ sơ đã xác nhận."""
    from sqlalchemy import delete
    chat = await _own_session(session, member_id, session_id)
    await session.execute(delete(ChatMessage).where(ChatMessage.session_id == chat.id))
    await session.delete(chat)
    await session.commit()
