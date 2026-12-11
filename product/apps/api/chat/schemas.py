from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, Field, field_validator
from product.config import ProductEnv
from product.db.models import MessageRole

_MAX_CHARS = ProductEnv().chat_max_chars

class SendMessageIn(BaseModel):
    content: str
    document_ids: list[UUID] = Field(default=[], max_length=3)   # id trả về từ POST /members/{member_id}/documents

    @field_validator("content")
    @classmethod
    def _content(cls, v: str) -> str:
        # Câu quá dài: chiếm CPU lâu (embedding + prompt của model 7B) mà không giúp gì cho câu trả lời
        if not v.strip():
            raise ValueError("Câu hỏi đang trống")
        if len(v) > _MAX_CHARS:
            raise ValueError(f"Câu hỏi quá dài ({len(v)} ký tự), tối đa {_MAX_CHARS} ký tự")
        return v

class ChatMessageOut(BaseModel):
    id: UUID
    role: MessageRole
    content: str
    attachments: list[UUID] | None = None
    model_config = {"from_attributes": True}

class ChatJobOut(BaseModel):
    id: str
    status: str                       # pending | done | error
    queue_position: int | None = None # pending và đang xếp hàng: 1 = được xử lý tiếp theo; None = đang xử lý / xong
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
