"""Dọn tài khoản dùng thử chung (PRODUCT_DEMO_EMAIL) về trạng thái như vừa đăng ký.

Chạy mỗi đêm trong tiến trình API (APScheduler, main.py, giờ PRODUCT_DEMO_RESET_AT). Chạy tay:
    python -m product.apps.api.auth.demo
(chạy tay trong tiến trình riêng thì không biết câu hỏi nào đang được trả lời — nên chạy lúc không ai dùng demo).

Giữ nguyên id của tài khoản, gia đình và thành viên "chính tôi" → người đang đăng nhập demo không bị văng ra; xoá:
- mọi thành viên khác do người thử thêm, cùng hồ sơ, ảnh, lịch, chat, ghi nhớ của tất cả thành viên;
- thông tin cá nhân đã sửa (tên, ngày sinh, ảnh đại diện...) → về giá trị gốc bên dưới;
- lời mời / kết nối với tài khoản khác; thành viên ở gia đình NGƯỜI KHÁC đang liên kết với demo được tách khỏi demo
  (vẫn nằm trong gia đình đó, chủ gia đình quản lý) — dữ liệu của gia đình người khác không bị xoá.
"""
import asyncio
import logging
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from product.config import ProductEnv
from product.db.models import Connection, Family, FamilyMember, MemberType, User
from .account import has_pending_chat, purge_member_data, unlink_files

log = logging.getLogger(__name__)
env = ProductEnv()

# Giống lúc tạo tài khoản demo (README: "Tài khoản dùng thử")
PROFILE = {"display_name": "Người dùng thử", "last_name": "Nguyễn", "first_name": "Demo",
           "date_of_birth": None, "gender": None, "phone": None}


async def reset_demo(session: AsyncSession, check_busy: bool = True) -> dict | None:
    """Trả về số liệu đã dọn; None nếu không cấu hình / chưa có tài khoản demo. Raise RuntimeError nếu đang bận."""
    if not env.demo_email:
        return None
    user = await session.scalar(select(User).where(func.lower(User.email) == env.demo_email.strip().lower()))
    if user is None:
        log.warning("PRODUCT_DEMO_EMAIL=%s chưa có tài khoản — bỏ qua dọn demo", env.demo_email)
        return None

    family = await session.scalar(select(Family).where(Family.owner_user_id == user.id))
    members = list(await session.scalars(select(FamilyMember).where(FamilyMember.family_id == family.id))) \
        if family else []
    if check_busy and has_pending_chat([m.id for m in members]):
        raise RuntimeError("đang có câu hỏi chưa trả lời xong")

    files = await purge_member_data(session, [m.id for m in members])
    keep = next((m for m in members if m.member_type == MemberType.SELF and m.linked_user_id == user.id), None)
    others = [m.id for m in members if m is not keep]
    if others:
        await session.execute(delete(FamilyMember).where(FamilyMember.id.in_(others)))

    for k, v in PROFILE.items():
        setattr(user, k, v)
    if family is None:                      # không nên xảy ra (tạo lúc đăng ký), nhưng dựng lại cho chắc
        family = Family(owner_user_id=user.id, name="")
        session.add(family)
        await session.flush()
    family.name = f"Gia đình của {user.display_name}"
    if keep is None:
        session.add(FamilyMember(family_id=family.id, member_type=MemberType.SELF, display_name=user.display_name,
                                 linked_user_id=user.id))
    else:
        keep.display_name, keep.dob, keep.avatar_path, keep.avatar_updated_at = user.display_name, None, None, None

    unlinked = (await session.execute(update(FamilyMember).where(
        FamilyMember.linked_user_id == user.id, FamilyMember.family_id != family.id).values(linked_user_id=None)
    )).rowcount
    connections = (await session.execute(delete(Connection).where(
        or_(Connection.requester_user_id == user.id, Connection.target_user_id == user.id)))).rowcount
    await session.commit()
    unlink_files(files)
    stats = {"members_removed": len(others), "files": len(files), "connections": connections,
             "unlinked_elsewhere": unlinked}
    log.info("đã dọn tài khoản demo: %s", stats)
    return stats


async def nightly_reset() -> None:
    """Job APScheduler: có người đang chờ câu trả lời thì thử lại mỗi phút, tối đa 30 phút."""
    from product.db.session import SessionLocal
    for _ in range(30):
        try:
            async with SessionLocal() as session:
                await reset_demo(session)
            return
        except RuntimeError as e:
            log.info("dọn demo: %s — thử lại sau 1 phút", e)
            await asyncio.sleep(60)
        except Exception:                                   # noqa: BLE001 — job nền: chỉ ghi log
            log.exception("dọn tài khoản demo thất bại")
            return
    log.warning("dọn demo: bỏ qua đêm nay (vẫn bận sau 30 phút)")


if __name__ == "__main__":
    async def _main():
        from product.db.session import SessionLocal, engine
        async with SessionLocal() as session:
            print(await reset_demo(session, check_busy=False))
        await engine.dispose()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main())
