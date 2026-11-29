"""Trí nhớ ngắn hạn: trong MỘT cuộc trò chuyện, agent nhận nguyên văn HISTORY_LIMIT tin gần nhất; phần cũ hơn được
tóm tắt dần vào chat_sessions.summary (thay vì bị cắt mất khi cuộc trò chuyện dài).
Tóm tắt chạy sau khi đã trả lời, theo lô (SUMMARIZE_BATCH tin) để không gọi LLM mỗi lượt.

Bắt trả JSON (danh sách ý): đưa transcript dạng "Người dùng: … / AURELIA: …" cho model 7B thì nó VIẾT TIẾP hội thoại
(bịa thêm lượt, lẫn tiếng Trung) thay vì tóm tắt — đã gặp khi test."""
import json
import logging
import re
from uuid import UUID
from langchain_openai import ChatOpenAI
from sqlalchemy import select
from product.config import ProductEnv
from product.db.models import ChatMessage, ChatSession, MessageRole
from product.db.session import SessionLocal

log = logging.getLogger(__name__)
env = ProductEnv()
SUMMARIZE_BATCH = 6
MAX_POINTS = 10
_CJK = re.compile(r"[一-鿿]")

SUMMARY_PROMPT = """Nhiệm vụ: TÓM TẮT (không viết tiếp, không trả lời) đoạn đầu một cuộc trò chuyện giữa người dùng và
trợ lý sức khoẻ, để trợ lý nhớ ngữ cảnh. Giữ lại: người dùng đã kể gì về bản thân / tình trạng (triệu chứng, hoàn
cảnh), đã hỏi gì, trợ lý đã khuyên gì, việc còn dang dở. Bỏ lời chào và nguồn tham khảo. Mỗi ý là một câu ngắn tiếng
Việt, tối đa {max_points} ý, chỉ dùng thông tin có trong đoạn dưới, không bịa thêm.

Các ý đã tóm tắt từ trước (giữ lại, gộp thêm ý mới):
{previous}

Đoạn hội thoại cần tóm tắt (nằm giữa <<< và >>>):
<<<
{messages}
>>>

Chỉ trả về JSON: {{"points": ["...", "..."]}}"""


def _fmt(m: ChatMessage) -> str:
    who = "[Người dùng]" if m.role == MessageRole.USER else "[Trợ lý]"
    return f"{who} {m.content[:1200]}"


def _parse(text: str) -> list[str]:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        pts = json.loads(m.group(0)).get("points") if m else None
    except (json.JSONDecodeError, AttributeError):
        return []
    if not isinstance(pts, list):
        return []
    out = []
    for p in pts:
        p = re.sub(r"\s+", " ", str(p)).strip(" -•")
        if 4 <= len(p) <= 300 and not _CJK.search(p):        # model lẫn tiếng Trung → bỏ ý đó
            out.append(p)
    return out[:MAX_POINTS]


async def summarize_if_needed(session_id: UUID, keep_last: int) -> bool:
    """Gộp các tin đã rơi khỏi cửa sổ keep_last (và chưa có trong bản tóm tắt) vào summary. True nếu có cập nhật."""
    async with SessionLocal() as s:
        chat = await s.get(ChatSession, session_id)
        if chat is None:
            return False
        msgs = list(await s.scalars(select(ChatMessage).where(ChatMessage.session_id == session_id)
                                    .order_by(ChatMessage.created_at)))
        old = msgs[:-keep_last] if len(msgs) > keep_last else []
        todo = [m for m in old if chat.summary_upto is None or m.created_at > chat.summary_upto]
        if len(todo) < SUMMARIZE_BATCH:
            return False
        llm = ChatOpenAI(base_url=env.llm_base_url, api_key=env.llm_api_key, model=env.llm_model, temperature=0,
                         timeout=180, max_retries=1, model_kwargs={"response_format": {"type": "json_object"}})
        previous = "\n".join(f"- {line}" for line in (chat.summary or "").splitlines() if line.strip()) or "(chưa có)"
        reply = await llm.ainvoke(SUMMARY_PROMPT.format(max_points=MAX_POINTS, previous=previous,
                                                        messages="\n".join(_fmt(m) for m in todo)))
        points = _parse(str(reply.content))
        if len(points) < 1:
            log.warning("tóm tắt cuộc %s: model không trả JSON hợp lệ, giữ bản cũ", session_id)
            return False
        chat.summary = "\n".join(points)
        chat.summary_upto = todo[-1].created_at
        await s.commit()
        return True


def context_block(chat: ChatSession) -> str | None:
    if not chat.summary:
        return None
    lines = "\n".join(f"- {p}" for p in chat.summary.splitlines() if p.strip())
    return f"Tóm tắt phần đầu của cuộc trò chuyện này (các tin cũ hơn không còn hiển thị nguyên văn):\n{lines}"
