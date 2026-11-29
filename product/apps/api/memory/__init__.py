"""Trí nhớ của AURELIA.
- short_term: tóm tắt dần phần cũ của MỘT cuộc trò chuyện (ngoài HISTORY_LIMIT tin nguyên văn).
- long_term: ghi nhớ về MỘT thành viên, dùng xuyên các cuộc trò chuyện; người dùng xem / thêm / xoá được.
post_turn chạy sau khi đã trả lời (không làm người dùng chờ)."""
import logging
from uuid import UUID

log = logging.getLogger(__name__)


async def post_turn(member_id: UUID, session_id: UUID, user_message_id: UUID | None, user_text: str,
                    keep_last: int) -> None:
    from . import long_term, short_term
    for name, job in (("trích ghi nhớ", long_term.extract_and_store(member_id, user_text, user_message_id)),
                      ("tóm tắt cuộc trò chuyện", short_term.summarize_if_needed(session_id, keep_last))):
        try:
            await job
        except Exception:                                    # noqa: BLE001 — trí nhớ lỗi không được làm hỏng chat
            log.exception("post_turn: %s lỗi (member %s)", name, member_id)
