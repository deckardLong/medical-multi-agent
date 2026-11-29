from datetime import datetime
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from product.apps.api.members.deps import readable_member, writable_member
from product.db.models import FamilyMember, MemoryCategory, MemorySource
from product.db.session import get_session
from . import long_term

router = APIRouter(prefix="/members/{member_id}/memories", tags=["memory"])


class MemoryOut(BaseModel):
    id: UUID
    content: str
    category: MemoryCategory
    source: MemorySource
    created_at: datetime
    updated_at: datetime
    model_config = {"from_attributes": True}


class MemoryIn(BaseModel):
    content: str


@router.get("", response_model=list[MemoryOut])
async def list_memories(member: FamilyMember = Depends(readable_member), session: AsyncSession = Depends(get_session)):
    """Những điều AURELIA ghi nhớ về thành viên này (mới cập nhật trước)."""
    return await long_term.list_memories(session, member.id)


@router.post("", response_model=MemoryOut, status_code=status.HTTP_201_CREATED)
async def add_memory(data: MemoryIn, member: FamilyMember = Depends(writable_member),
                     session: AsyncSession = Depends(get_session)):
    """Tự thêm một ghi nhớ (thói quen, sở thích, hoàn cảnh). Dị ứng/bệnh/thuốc → 400, hãy thêm ở mục Hồ sơ."""
    try:
        return await long_term.add_manual(session, member.id, data.content)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(memory_id: UUID, member: FamilyMember = Depends(writable_member),
                        session: AsyncSession = Depends(get_session)):
    try:
        await long_term.delete_memory(session, member.id, memory_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_memories(member: FamilyMember = Depends(writable_member), session: AsyncSession = Depends(get_session)):
    """Xoá toàn bộ ghi nhớ của thành viên này."""
    await long_term.clear(session, member.id)
