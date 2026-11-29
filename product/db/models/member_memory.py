import enum
import uuid
from datetime import datetime
from sqlalchemy import DateTime, Enum as SAEnum, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base, TimestampMixin, uuid_pk


class MemoryCategory(str, enum.Enum):
    PREFERENCE = "preference"      # cách muốn được trả lời, sở thích (vd thích uống siro hơn viên)
    LIFESTYLE = "lifestyle"        # ăn uống, giờ giấc, vận động, công việc
    CONTEXT = "context"            # hoàn cảnh sống, người chăm sóc, khó khăn (vd khó nuốt viên to)
    GOAL = "goal"                  # mục tiêu sức khoẻ (vd muốn giảm 5kg)


class MemorySource(str, enum.Enum):
    CHAT = "chat"                  # AURELIA tự trích từ lời người dùng
    MANUAL = "manual"              # người dùng tự thêm


class MemberMemory(Base, TimestampMixin):
    """Trí nhớ dài hạn của AURELIA về MỘT thành viên, dùng xuyên các cuộc trò chuyện.
    KHÔNG chứa dị ứng / bệnh / thuốc / xét nghiệm: những thứ đó là hồ sơ y tế, đi qua luồng đề xuất → xác nhận.
    Ghi nhớ là thông tin chưa xác minh, chỉ để cá nhân hoá câu trả lời."""
    __tablename__ = "member_memories"

    id = uuid_pk()
    member_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("family_members.id", ondelete="CASCADE"), index=True)
    content: Mapped[str] = mapped_column(Text)
    category: Mapped[MemoryCategory] = mapped_column(SAEnum(MemoryCategory, name="memory_category"))
    source: Mapped[MemorySource] = mapped_column(SAEnum(MemorySource, name="memory_source"))
    # Vector BGE-M3 (dense, 1024 chiều) để tìm ghi nhớ liên quan tới câu hỏi; mỗi thành viên chỉ vài chục ghi nhớ
    # nên tính cosine trong Python, không cần pgvector
    embedding: Mapped[list[float] | None] = mapped_column(JSONB, nullable=True)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
