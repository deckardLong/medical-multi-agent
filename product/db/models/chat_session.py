import uuid
from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin, uuid_pk

class ChatSession(Base, TimestampMixin):
    __tablename__ = "chat_sessions"

    id = uuid_pk()
    member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("family_members.id"))
    # Trí nhớ ngắn hạn: agent nhận nguyên văn HISTORY_LIMIT tin gần nhất; phần cũ hơn của CÙNG cuộc trò chuyện được
    # tóm tắt dần vào đây (thay vì bị cắt mất). summary_upto = created_at của tin cuối cùng đã nằm trong bản tóm tắt.
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_upto: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
