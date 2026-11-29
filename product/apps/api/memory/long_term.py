"""Trí nhớ dài hạn: điều người dùng kể về một thành viên (thói quen, sở thích, hoàn cảnh, mục tiêu), dùng xuyên các
cuộc trò chuyện.

- Chỉ trích từ CHÍNH lời người dùng — không từ tài liệu tra cứu / kết quả web / ảnh đơn thuốc, nên nội dung độc hại
  trong tài liệu không thể "cài" ghi nhớ (prompt injection gián tiếp).
- Không lưu dị ứng / bệnh / thuốc / xét nghiệm (rules.medical_reason) và thông tin định danh (rules.has_pii).
- Khi trả lời, chỉ đưa vào ngữ cảnh các ghi nhớ LIÊN QUAN câu hỏi (cosine BGE-M3), đánh dấu là chưa xác minh.
"""
import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from uuid import UUID
import numpy as np
from langchain_openai import ChatOpenAI
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from product.config import ProductEnv
from product.db.models import FamilyMember, MemberMemory, MemoryCategory, MemorySource
from product.db.session import SessionLocal
from . import rules

log = logging.getLogger(__name__)
env = ProductEnv()

MAX_PER_MEMBER = 100
DUPLICATE_SIM = 0.9          # ghi nhớ mới gần như trùng ghi nhớ cũ → thay nội dung cũ, không thêm dòng mới
RELEVANT_SIM = 0.4           # ngưỡng "liên quan câu hỏi" khi thành viên có nhiều ghi nhớ
QUERY_SIM = 0.42             # ghép ghi nhớ vào truy vấn tra cứu (đo: "bổ sung sắt" ~ "ăn chay" = 0.44; ghép vào thì tài liệu
                             # tra về chuyển sang nguồn sắt thực vật, "thịt" trong tài liệu 9 → 1 lần)
ALWAYS_ALL = 6               # ít ghi nhớ thì đưa hết (rẻ, và tránh bỏ sót do ngưỡng)
TOP_K = 5

# Prompt cố ý KHÔNG có ví dụ cụ thể: model 7B chép nguyên ví dụ thành ghi nhớ dù người dùng không nói (đã gặp:
# "Sống một mình"). Ghi nhớ còn phải qua rules.grounded (từ ngữ có trong lời người dùng).
EXTRACT_PROMPT = """Bạn trích GHI NHỚ DÀI HẠN cho trợ lý sức khoẻ gia đình, từ lời người dùng nói về {who}.

Chỉ ghi những điều người dùng KHẲNG ĐỊNH, ổn định, có ích cho các lần tư vấn sau:
- lifestyle: ăn uống, giờ giấc, công việc, vận động
- preference: sở thích, cách muốn được hướng dẫn
- context: hoàn cảnh sống, khó khăn khi chăm sóc sức khoẻ
- goal: mục tiêu sức khoẻ

KHÔNG ghi:
- dị ứng, bệnh, chẩn đoán, thuốc đang dùng, liều, kết quả xét nghiệm, chỉ số (đó là hồ sơ y tế, lưu chỗ khác)
- triệu chứng nhất thời (vd "hôm nay đau đầu"), câu hỏi, điều chỉ đang băn khoăn
- số điện thoại, địa chỉ, email, giấy tờ

Mỗi ghi nhớ là một câu ngắn tiếng Việt, không chủ ngữ, tối đa 3 ghi nhớ. Không có gì đáng nhớ thì trả danh sách rỗng.

Lời người dùng:
<<<
{text}
>>>

Chỉ trả về JSON: {{"memories": [{{"content": "...", "category": "lifestyle|preference|context|goal"}}]}}"""


def _llm() -> ChatOpenAI:
    return ChatOpenAI(base_url=env.llm_base_url, api_key=env.llm_api_key, model=env.llm_model, temperature=0,
                      timeout=180, max_retries=1, model_kwargs={"response_format": {"type": "json_object"}})


def _embed(texts: list[str]) -> list[list[float]]:
    from product.apps.agent.tools.medical_retrieval_tool import _embedder   # dùng lại BGE-M3 đã nạp cho tra cứu
    dense = _embedder.encode_queries(texts).dense
    return [(v / (np.linalg.norm(v) or 1.0)).astype(float).tolist() for v in dense]


def _cos(a: list[float], b: list[float]) -> float:
    return float(np.dot(a, b))       # vector đã chuẩn hoá


async def list_memories(session: AsyncSession, member_id: UUID) -> list[MemberMemory]:
    return list(await session.scalars(select(MemberMemory).where(MemberMemory.member_id == member_id)
                                      .order_by(MemberMemory.updated_at.desc())))


async def _store(session: AsyncSession, member_id: UUID, items: list[tuple[str, MemoryCategory]],
                 source: MemorySource, source_message_id: UUID | None = None) -> list[MemberMemory]:
    """Lưu ghi nhớ, giữ tối đa MAX_PER_MEMBER (bỏ cái lâu không dùng nhất). Gần trùng ghi nhớ cũ: người dùng tự
    thêm → thay cách diễn đạt; AURELIA tự trích → bỏ qua (giữ bản cũ, không "cập nhật" thừa)."""
    if not items:
        return []
    vecs = await asyncio.to_thread(_embed, [c for c, _ in items])
    existing = await list_memories(session, member_id)
    saved = []
    for (content, cat), vec in zip(items, vecs):
        dup = next((m for m in existing if m.embedding and _cos(m.embedding, vec) >= DUPLICATE_SIM), None)
        if dup and source == MemorySource.CHAT:
            continue
        if dup:                                     # người dùng tự viết lại cùng ý → lấy cách diễn đạt mới
            dup.content, dup.category, dup.embedding = content, cat, vec
            dup.updated_at = datetime.now(timezone.utc)
            saved.append(dup)
            continue
        m = MemberMemory(member_id=member_id, content=content, category=cat, source=source, embedding=vec,
                         source_message_id=source_message_id)
        session.add(m)
        existing.append(m)
        saved.append(m)
    await session.flush()
    if len(existing) > MAX_PER_MEMBER:
        oldest = sorted(existing, key=lambda m: m.last_used_at or m.updated_at or datetime.min.replace(tzinfo=timezone.utc))
        for m in oldest[: len(existing) - MAX_PER_MEMBER]:
            await session.delete(m)
    await session.commit()
    return saved


async def add_manual(session: AsyncSession, member_id: UUID, content: str) -> MemberMemory:
    """Người dùng tự thêm ghi nhớ. Thông tin y tế / định danh bị từ chối (ValueError → 400)."""
    content = re.sub(r"\s+", " ", content or "").strip()
    if not 3 <= len(content) <= 300:
        raise ValueError("Ghi nhớ cần từ 3 đến 300 ký tự")
    if reason := rules.medical_reason(content):
        raise ValueError(f"Không lưu vào ghi nhớ: {reason}.")
    if rules.has_pii(content):
        raise ValueError("Không lưu số điện thoại, email hay giấy tờ vào ghi nhớ.")
    return (await _store(session, member_id, [(content, MemoryCategory.CONTEXT)], MemorySource.MANUAL))[0]


async def delete_memory(session: AsyncSession, member_id: UUID, memory_id: UUID) -> None:
    m = await session.get(MemberMemory, memory_id)
    if m is None or m.member_id != member_id:        # ghi nhớ của thành viên khác → 404
        raise LookupError("Không tìm thấy ghi nhớ")
    await session.delete(m)
    await session.commit()


async def clear(session: AsyncSession, member_id: UUID) -> None:
    await session.execute(delete(MemberMemory).where(MemberMemory.member_id == member_id))
    await session.commit()


async def relevant(session: AsyncSession, member_id: UUID, query: str) -> tuple[list[MemberMemory], list[MemberMemory]]:
    """(ghi nhớ đưa vào ngữ cảnh, ghi nhớ RẤT liên quan để đưa vào câu truy vấn tra cứu).
    Ngữ cảnh: ít ghi nhớ thì lấy hết, nhiều thì TOP_K liên quan nhất. Truy vấn: chỉ ghi nhớ có cosine ≥ QUERY_SIM, để
    tài liệu tra về đã hợp hoàn cảnh (vd "bổ sung sắt" + "ăn chay" → nguồn sắt thực vật) mà không làm lệch tra cứu."""
    mems = await list_memories(session, member_id)
    if not mems:
        return [], []
    qv = (await asyncio.to_thread(_embed, [query]))[0]
    scored = sorted(((_cos(m.embedding, qv), m) for m in mems if m.embedding), key=lambda x: -x[0])
    ctx = mems if len(mems) <= ALWAYS_ALL else [m for sc, m in scored[:TOP_K] if sc >= RELEVANT_SIM]
    for_query = [m for sc, m in scored[:2] if sc >= QUERY_SIM]
    if ctx:
        now = datetime.now(timezone.utc)
        for m in ctx:
            m.last_used_at = now
        await session.commit()
    return ctx, for_query


def augment_query(query: str, mems: list[MemberMemory]) -> str:
    return f"{query} ({'; '.join(m.content for m in mems)})" if mems else query


def context_block(mems: list[MemberMemory], name: str) -> str | None:
    if not mems:
        return None
    lines = "\n".join(f"- {m.content}" for m in mems)
    return (f"GHI NHỚ về {name} từ các cuộc trò chuyện trước (do người dùng tự kể):\n{lines}\n"
            "Khi trả lời câu hỏi tiếp theo, PHẢI điều chỉnh lời khuyên cho hợp các ghi nhớ trên và nói rõ là đã tính "
            "tới (ví dụ ăn chay thì không gợi ý thịt, cá; khó nuốt viên thì nhắc hỏi dược sĩ dạng siro/gói). "
            "Ghi nhớ CHƯA được xác minh: KHÔNG dùng thay hồ sơ y tế đã xác nhận, KHÔNG suy ra dị ứng, bệnh hay liều "
            "thuốc từ đây.")


def _parse(text: str) -> list[dict]:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        return []
    items = data.get("memories") if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


async def extract_and_store(member_id: UUID, user_text: str, source_message_id: UUID | None) -> list[MemberMemory]:
    """Chạy SAU khi đã trả lời (không làm người dùng chờ). Lỗi không ảnh hưởng cuộc trò chuyện."""
    if not rules.worth_extracting(user_text):
        return []
    async with SessionLocal() as session:
        member = await session.get(FamilyMember, member_id)
        if member is None:
            return []
        # Không đưa danh sách ghi nhớ cũ vào prompt: model 7B hay chép lại nguyên danh sách; chống trùng bằng embedding
        prompt = EXTRACT_PROMPT.format(who=f"{member.display_name} (thành viên đang được tư vấn)", text=user_text[:2000])
        reply = await _llm().ainvoke(prompt)
        items = []
        for it in _parse(str(reply.content))[:3]:
            content = re.sub(r"\s+", " ", str((it or {}).get("content") or "")).strip().rstrip(".")
            content = content[:1].upper() + content[1:]
            try:
                cat = MemoryCategory(str(it.get("category") or "context").lower())
            except ValueError:
                cat = MemoryCategory.CONTEXT
            # Lọc cố định sau LLM: model nhỏ vẫn hay ghi dị ứng/thuốc vào dù prompt đã cấm
            if (3 <= len(content) <= 200 and not rules.medical_reason(content) and not rules.has_pii(content)
                    and rules.grounded(content, user_text)):          # chặn ghi nhớ bịa (không có trong lời người dùng)
                items.append((content, cat))
        return await _store(session, member_id, items, MemorySource.CHAT, source_message_id)
