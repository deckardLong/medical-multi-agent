"""Chat chạy nền: POST trả ngay job_id, client hỏi kết quả theo chu kỳ.

Lý do: khi đưa backend ra Internet qua Cloudflare Tunnel (docs/DEPLOY.md), mọi request bị cắt sau ~100 giây (lỗi 524),
trong khi đọc ảnh đơn thuốc trên CPU mất 3–5 phút và chat có tra web có thể > 100 giây. Với job + polling, không request
nào kéo dài quá vài giây. POST /members/{id}/chat (chờ trực tiếp) vẫn giữ cho client cũ và evaluation.

Job lưu trong bộ nhớ của tiến trình: đúng với cách chạy hiện tại (1 worker). Server khởi động lại thì job đang chạy mất,
GET trả 404 và client tải lại lịch sử chat (câu hỏi đã được lưu trước khi job bắt đầu).

Giới hạn tải (model chạy trên CPU, một máy 16GB): tối đa `chat_concurrency` câu được xử lý cùng lúc, các câu sau xếp hàng
theo thứ tự gửi (client thấy vị trí qua queue_position); tổng đang xử lý + xếp hàng không quá `chat_queue_max`; mỗi người
dùng chỉ có một câu chưa xong. Đếm số câu mỗi giờ nằm ở router (ratelimit.CHAT_PER_USER).
"""
import asyncio
import itertools
import logging
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID
from product.config import ProductEnv
from product.db.session import SessionLocal
from product.apps.api import memory
from . import service

log = logging.getLogger(__name__)
JOB_TTL_SECONDS = 3600
_env = ProductEnv()
_seq = itertools.count()                     # thứ tự gửi → vị trí trong hàng đợi


@dataclass
class ChatJob:
    id: str
    member_id: UUID
    user_id: UUID | None = None               # người gửi (mỗi người chỉ một câu chưa xong, dù hỏi cho thành viên nào)
    status: str = "pending"                   # pending | done | error
    reply: object | None = None               # ChatMessage khi done
    error: str | None = None
    started: bool = False                     # đã có chỗ xử lý (False = đang xếp hàng)
    seq: int = field(default_factory=lambda: next(_seq))
    created: float = field(default_factory=time.monotonic)

    @property
    def queue_position(self) -> int | None:
        if self.status != "pending" or self.started:
            return None
        return 1 + sum(1 for j in _jobs.values() if j.status == "pending" and not j.started and j.seq < self.seq)


_jobs: dict[str, ChatJob] = {}
_tasks: set[asyncio.Task] = set()            # giữ tham chiếu: asyncio chỉ giữ weakref, task có thể bị GC giữa chừng
# Semaphore của asyncio đánh thức người chờ theo thứ tự (FIFO) → đúng thứ tự xếp hàng hiển thị cho client
_slots = asyncio.Semaphore(max(1, _env.chat_concurrency))
_direct = 0                                  # câu hỏi qua POST /chat (chờ trực tiếp) đang xử lý hoặc chờ chỗ


class Busy(Exception):
    """Người dùng / thành viên đang có một câu hỏi chưa trả lời xong."""


class Overloaded(Exception):
    """Hàng đợi đã đầy."""


def load() -> int:
    """Số câu hỏi đang xử lý + đang xếp hàng (cả job nền lẫn POST /chat chờ trực tiếp)."""
    return _direct + sum(1 for j in _jobs.values() if j.status == "pending")


@asynccontextmanager
async def direct_slot():
    """Cho POST /chat (chờ trực tiếp): cùng hàng đợi và cùng giới hạn với job nền."""
    global _direct
    if load() >= _env.chat_queue_max:
        raise Overloaded(OVERLOADED)
    _direct += 1
    try:
        async with _slots:
            yield
    finally:
        _direct -= 1


OVERLOADED = "AURELIA đang bận trả lời nhiều người, vui lòng thử lại sau vài phút."


def _sweep() -> None:
    now = time.monotonic()
    for k in [k for k, j in _jobs.items() if j.status != "pending" and now - j.created > JOB_TTL_SECONDS]:
        del _jobs[k]


async def _run(job: ChatJob, content: str, document_ids: list[UUID]) -> None:
    try:
        async with _slots:
            job.started = True
            async with SessionLocal() as s:
                job.reply, _ = await service.send_message_traced(s, job.member_id, content, document_ids)
            job.status = "done"
        # Ngoài _slots: người đang xếp hàng không phải chờ phần trích ghi nhớ của câu trước
        # Sau khi đã có câu trả lời (client thấy ngay): trích ghi nhớ dài hạn + tóm tắt ngắn hạn
        await memory.post_turn(job.member_id, job.reply.session_id, None, content, service.HISTORY_LIMIT)
    except ValueError as e:                   # vd document_ids không thuộc thành viên
        job.status, job.error = "error", str(e)
    except Exception:                         # noqa: BLE001 — lỗi model/DB: không lộ chi tiết nội bộ cho client
        log.exception("chat job %s lỗi", job.id)
        job.status, job.error = "error", "AURELIA gặp lỗi khi xử lý câu hỏi, vui lòng thử lại."


async def start(member_id: UUID, content: str, document_ids: list[UUID], user_id: UUID | None = None) -> ChatJob:
    """member_id đã được router kiểm tra quyền ghi (members.deps.writable_member)."""
    _sweep()
    if has_pending(member_id) or (user_id is not None and any(
            j.user_id == user_id and j.status == "pending" for j in _jobs.values())):
        raise Busy("AURELIA vẫn đang trả lời câu hỏi trước, vui lòng chờ một chút.")
    if load() >= _env.chat_queue_max:
        raise Overloaded(OVERLOADED)
    job = ChatJob(id=uuid.uuid4().hex, member_id=member_id, user_id=user_id)
    _jobs[job.id] = job
    task = asyncio.create_task(_run(job, content, document_ids))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    # Nhường một nhịp: còn chỗ trống thì task nhận chỗ ngay (started=True) → response đầu tiên không báo "đang xếp hàng" sai
    await asyncio.sleep(0)
    return job


def spawn(coro) -> None:
    """Chạy nền một coroutine (giữ tham chiếu để không bị GC giữa chừng)."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def has_pending(member_id: UUID) -> bool:
    return any(j.member_id == member_id and j.status == "pending" for j in _jobs.values())


def get(member_id: UUID, job_id: str) -> ChatJob | None:
    """Job của thành viên khác → None (router trả 404, như mọi tài nguyên theo thành viên)."""
    job = _jobs.get(job_id)
    return job if job is not None and job.member_id == member_id else None
