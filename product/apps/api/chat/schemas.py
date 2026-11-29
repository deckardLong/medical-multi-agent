from datetime import datetime
from uuid import UUID
from pydantic import BaseModel
from product.db.models import MessageRole

class SendMessageIn(BaseModel):
    content: str
    document_ids: list[UUID] = []   # id trả về từ POST /members/{member_id}/documents

class ChatMessageOut(BaseModel):
    id: UUID
    role: MessageRole
    content: str
    attachments: list[UUID] | None = None
    model_config = {"from_attributes": True}

class ChatJobOut(BaseModel):
    id: str
    status: str                       # pending | done | error
    reply: ChatMessageOut | None = None
    error: str | None = None
    model_config = {"from_attributes": True}



class ChatSessionOut(BaseModel):
    id: UUID
    created_at: datetime
    last_message_at: datetime
    message_count: int
    title: str | None                # câu hỏi đầu tiên; None nếu cuộc còn trống
    is_current: bool                 # cuộc mới nhất: tin nhắn mới được ghi vào đây
