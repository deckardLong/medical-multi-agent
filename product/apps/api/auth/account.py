"""Quản lý tài khoản: đổi/đặt mật khẩu, quên mật khẩu (link qua email), xoá tài khoản cùng toàn bộ dữ liệu.

Token đặt lại mật khẩu là JWT ký bằng khoá RIÊNG (jwt_secret + hậu tố) → không dùng được làm access token, và ngược lại.
Token mang "dấu vân tay" của mật khẩu hiện tại: đặt lại xong (mật khẩu đổi) thì token tự hết hiệu lực → dùng được một lần,
không cần bảng lưu token trong database.
"""
import asyncio
import hashlib
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID
from jose import JWTError, jwt
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from product.config import ProductEnv
from product.db.models import (
    CalendarEvent, ChatMessage, ChatSession, Connection, Document, Family, FamilyMember, MedicalRecord, MemberMemory,
    User,
)
from product.apps.api.calendar.notify import send_email, smtp_enabled
from .security import hash_password, verify_password

log = logging.getLogger(__name__)
env = ProductEnv()
_RESET_KEY = env.jwt_secret + ":password-reset"
_tasks: set[asyncio.Task] = set()


class Forbidden(Exception):
    """Thao tác không được phép với tài khoản này (vd tài khoản demo dùng chung) → 403."""


class WrongCredential(Exception):
    """Mật khẩu hiện tại / email xác nhận không đúng → 400."""


class Busy(Exception):
    """Đang có câu hỏi chưa trả lời xong (câu trả lời sẽ ghi vào dữ liệu sắp xoá) → 409."""


class MailDisabled(Exception):
    """Máy chủ chưa cấu hình SMTP → 503."""


def _guard_demo(user: User, action: str) -> None:
    if env.is_demo(user.email):
        raise Forbidden(f"Tài khoản dùng thử chung không {action} được.")


def _fingerprint(user: User) -> str:
    return hashlib.sha256(f"{user.id}|{user.password_hash or ''}".encode()).hexdigest()[:24]


# ---------------- Đổi / đặt mật khẩu ----------------
async def change_password(session: AsyncSession, user: User, current: str | None, new: str) -> None:
    _guard_demo(user, "đổi mật khẩu")
    if user.password_hash:
        if not current or not verify_password(current, user.password_hash):
            raise WrongCredential("Mật khẩu hiện tại không đúng")
        if verify_password(new, user.password_hash):
            raise WrongCredential("Mật khẩu mới phải khác mật khẩu hiện tại")
    # Chưa có mật khẩu (chỉ đăng nhập Google/Facebook): đặt mới — người dùng đã chứng minh sở hữu tài khoản bằng JWT
    user.password_hash = hash_password(new)
    await session.commit()


# ---------------- Quên mật khẩu ----------------
def make_reset_token(user: User) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=env.password_reset_minutes)
    return jwt.encode({"sub": str(user.id), "fp": _fingerprint(user), "exp": exp}, _RESET_KEY, algorithm="HS256")


async def request_reset(session: AsyncSession, email: str) -> None:
    """Luôn "thành công" với client (không lộ email nào đã đăng ký); chỉ gửi mail khi email có tài khoản.
    Gửi mail chạy nền: thời gian phản hồi như nhau dù email có hay không."""
    if not smtp_enabled():
        raise MailDisabled("Máy chủ chưa bật gửi email nên chưa đặt lại mật khẩu được. Vui lòng liên hệ quản trị viên.")
    user = await session.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if user is None or env.is_demo(user.email):
        return
    link = f"{env.public_web_url}/reset-password?token={make_reset_token(user)}"
    body = (f"Xin chào {user.display_name},\n\n"
            "Có người (hy vọng là bạn) vừa yêu cầu đặt lại mật khẩu AURELIA cho tài khoản này. "
            f"Mở link dưới đây trong {env.password_reset_minutes} phút để đặt mật khẩu mới:\n\n{link}\n\n"
            "Link chỉ dùng được một lần. Nếu bạn không yêu cầu, hãy bỏ qua email này — mật khẩu hiện tại vẫn giữ nguyên.\n\n"
            "AURELIA — trợ lý sức khoẻ gia đình")

    async def _send():
        try:
            await send_email(user.email, "[AURELIA] Đặt lại mật khẩu", body)
        except Exception:                                      # noqa: BLE001 — chỉ ghi log, không lộ cho client
            log.exception("gửi email đặt lại mật khẩu thất bại")

    task = asyncio.create_task(_send())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def reset_password(session: AsyncSession, token: str, new: str) -> User:
    invalid = WrongCredential("Link đặt lại mật khẩu không hợp lệ, đã hết hạn hoặc đã được dùng. Hãy yêu cầu link mới.")
    try:
        claims = jwt.decode(token, _RESET_KEY, algorithms=["HS256"])
        user = await session.get(User, UUID(claims["sub"]))
    except (JWTError, KeyError, ValueError):
        raise invalid
    if user is None or claims.get("fp") != _fingerprint(user) or env.is_demo(user.email):
        raise invalid
    user.password_hash = hash_password(new)
    user.email_verified = True            # vừa chứng minh sở hữu hộp thư (mở được link trong email)
    await session.commit()
    return user


# ---------------- Xoá tài khoản ----------------
async def delete_account(session: AsyncSession, user: User, password: str | None, confirm_email: str | None) -> None:
    """Xoá vĩnh viễn: tài khoản, liên kết Google/Facebook, các gia đình do người này sở hữu (mọi thành viên trong đó),
    hồ sơ của chính người này khi được liên kết vào gia đình người khác, cùng hồ sơ, lịch, chat, ghi nhớ, ảnh của các
    thành viên đó. Gia đình của người khác vẫn giữ nguyên (chỉ mất thành viên đại diện cho người này)."""
    _guard_demo(user, "bị xoá")
    if user.password_hash:
        if not password or not verify_password(password, user.password_hash):
            raise WrongCredential("Mật khẩu không đúng")
    elif (confirm_email or "").strip().lower() != user.email.lower():
        raise WrongCredential("Email xác nhận không khớp với email tài khoản")

    owned = select(Family.id).where(Family.owner_user_id == user.id).scalar_subquery()
    member_ids = list(await session.scalars(select(FamilyMember.id).where(
        or_(FamilyMember.family_id.in_(owned), FamilyMember.linked_user_id == user.id))))

    if has_pending_chat(member_ids):
        raise Busy("AURELIA đang trả lời một câu hỏi của bạn, vui lòng chờ xong rồi xoá tài khoản.")

    files = await purge_member_data(session, member_ids)
    await session.execute(delete(FamilyMember).where(FamilyMember.id.in_(member_ids)))
    await session.execute(delete(Family).where(Family.owner_user_id == user.id))
    await session.execute(delete(Connection).where(
        or_(Connection.requester_user_id == user.id, Connection.target_user_id == user.id)))
    await session.execute(delete(User).where(User.id == user.id))   # oauth_accounts CASCADE
    await session.commit()

    unlink_files(files)
    log.info("đã xoá tài khoản %s (%d thành viên, %d file)", user.id, len(member_ids), len(files))


# ---------------- Dùng chung: xoá tài khoản và dọn tài khoản demo (auth/demo.py) ----------------
def has_pending_chat(member_ids: list[UUID]) -> bool:
    from product.apps.api.chat import jobs              # import muộn: chat kéo theo agent/model
    return any(jobs.has_pending(m) for m in member_ids)


async def purge_member_data(session: AsyncSession, member_ids: list[UUID]) -> list[str]:
    """Xoá mọi dữ liệu GẮN VỚI các thành viên (hồ sơ, ảnh tài liệu, lịch, chat, ghi nhớ) nhưng chưa xoá chính các
    thành viên. Chưa commit. Trả về các file trên đĩa cần xoá — gọi unlink_files SAU khi commit (DB lỗi thì dữ liệu
    vẫn nguyên vẹn, không mất ảnh). Thêm bảng mới gắn với thành viên thì thêm vào đây."""
    if not member_ids:
        return []
    files = [p for p in await session.scalars(select(Document.storage_path).where(Document.member_id.in_(member_ids)))]
    files += [p for p in await session.scalars(select(FamilyMember.avatar_path).where(
        FamilyMember.id.in_(member_ids), FamilyMember.avatar_path.is_not(None)))]

    docs = select(Document.id).where(Document.member_id.in_(member_ids)).scalar_subquery()
    sessions = select(ChatSession.id).where(ChatSession.member_id.in_(member_ids)).scalar_subquery()
    # Thứ tự theo khoá ngoại (phần lớn là NO ACTION): hồ sơ → tài liệu → lịch (reminder_logs CASCADE) → ghi nhớ →
    # tin nhắn → phiên chat. Thành viên bị xoá sau đó thì member_memories cũng CASCADE, nhưng thành viên được giữ
    # lại (dọn demo) thì phải xoá ghi nhớ ở đây.
    await session.execute(update(MedicalRecord).where(MedicalRecord.source_document_id.in_(docs))
                          .values(source_document_id=None))          # hồ sơ (của người khác) trỏ vào ảnh sắp xoá
    await session.execute(delete(MedicalRecord).where(MedicalRecord.member_id.in_(member_ids)))
    await session.execute(delete(Document).where(Document.member_id.in_(member_ids)))
    await session.execute(delete(CalendarEvent).where(CalendarEvent.member_id.in_(member_ids)))
    await session.execute(delete(MemberMemory).where(MemberMemory.member_id.in_(member_ids)))
    await session.execute(delete(ChatMessage).where(ChatMessage.session_id.in_(sessions)))
    await session.execute(delete(ChatSession).where(ChatSession.member_id.in_(member_ids)))
    return files


def unlink_files(files: list[str]) -> None:
    for p in files:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            log.warning("không xoá được file %s", p)
