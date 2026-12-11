from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from product.db.models import FamilyMember
from product.db.session import get_session
from product.apps.api.auth.deps import get_current_user
from product.apps.api.members.deps import readable_member, writable_member
from product.apps.api import memory, ratelimit
from . import jobs, service
from .schemas import ChatJobOut, ChatMessageOut, ChatSessionOut, SendMessageIn

router = APIRouter(prefix="/members/{member_id}/chat", tags=["chat"])

def _check_rate(request: Request, user) -> str:
    """Còn lượt hỏi trong giờ này không (chưa ghi nhận: chỉ tính câu được nhận xử lý). Trả key để ghi nhận sau."""
    key = ratelimit.chat_key(request, user)
    ratelimit.check(ratelimit.CHAT_PER_USER, key, record=False, message=ratelimit.CHAT_LIMIT_MESSAGE)
    return key


@router.post("", response_model=ChatMessageOut)
async def send(data: SendMessageIn, request: Request, member: FamilyMember = Depends(writable_member),
               user=Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    key = _check_rate(request, user)
    try:
        async with jobs.direct_slot():          # cùng hàng đợi với job nền: không vượt được giới hạn bằng endpoint này
            ratelimit.CHAT_PER_USER.add(key)
            reply = await service.send_message(session, member.id, data.content, data.document_ids)
    except jobs.Overloaded as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e), headers={"Retry-After": "60"})
    except ValueError as e:                     # document_ids không thuộc member
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    # Trí nhớ chạy nền sau khi trả lời (không làm request này chậm thêm)
    jobs.spawn(memory.post_turn(member.id, reply.session_id, None, data.content, service.HISTORY_LIMIT))
    return reply


@router.get("", response_model=list[ChatMessageOut])
async def history(member: FamilyMember = Depends(readable_member), session: AsyncSession = Depends(get_session)):
    return await service.get_history(session, member.id)


# ---------- Chạy nền + hỏi kết quả (dùng khi đi qua proxy cắt request dài, vd Cloudflare Tunnel ~100 giây) ----------
@router.post("/jobs", response_model=ChatJobOut, status_code=status.HTTP_202_ACCEPTED)
async def start_job(data: SendMessageIn, request: Request, member: FamilyMember = Depends(writable_member),
                    user=Depends(get_current_user), session: AsyncSession = Depends(get_session)):
    """Trả ngay job_id; câu trả lời lấy ở GET .../chat/jobs/{job_id} (queue_position khi đang xếp hàng)."""
    key = _check_rate(request, user)
    try:
        await service._load_attachments(session, member.id, data.document_ids)   # sai document_ids → 400 ngay
        job = await jobs.start(member.id, data.content, data.document_ids, user_id=user.id)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    except jobs.Busy as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    except jobs.Overloaded as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e), headers={"Retry-After": "60"})
    ratelimit.CHAT_PER_USER.add(key)            # chỉ tính câu đã được nhận (bị từ chối vì bận/đầy thì không mất lượt)
    return job


@router.get("/jobs/{job_id}", response_model=ChatJobOut)
async def get_job(job_id: str, member: FamilyMember = Depends(readable_member)):
    job = jobs.get(member.id, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Không tìm thấy yêu cầu (máy chủ có thể vừa khởi động lại)")
    return job


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def start_new_session(member: FamilyMember = Depends(writable_member), session: AsyncSession = Depends(get_session)):
    """Bắt đầu cuộc trò chuyện mới: lịch sử hiển thị và ngữ cảnh gửi cho AURELIA bắt đầu lại từ đầu."""
    if jobs.has_pending(member.id):
        # câu trả lời đang chạy sẽ được lưu vào cuộc cũ → người dùng không thấy; bắt chờ xong
        raise HTTPException(status.HTTP_409_CONFLICT, "AURELIA đang trả lời câu hỏi trước, vui lòng chờ xong rồi tạo cuộc trò chuyện mới.")
    chat = await service.new_session(session, member.id)
    return {"id": str(chat.id)}



@router.get("/sessions", response_model=list[ChatSessionOut])
async def list_sessions(member: FamilyMember = Depends(readable_member), session: AsyncSession = Depends(get_session)):
    """Danh sách cuộc trò chuyện (mới nhất trước) để xem lại."""
    return await service.list_sessions(session, member.id)


@router.get("/sessions/{session_id}/messages", response_model=list[ChatMessageOut])
async def session_messages(session_id: UUID, member: FamilyMember = Depends(readable_member),
                           session: AsyncSession = Depends(get_session)):
    try:
        return await service.session_messages(session, member.id, session_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(session_id: UUID, member: FamilyMember = Depends(writable_member),
                         session: AsyncSession = Depends(get_session)):
    if jobs.has_pending(member.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "AURELIA đang trả lời câu hỏi, vui lòng chờ xong rồi xoá.")
    try:
        await service.delete_session(session, member.id, session_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))
