from fastapi import Depends, HTTPException, Request, status, APIRouter
from fastapi.security import OAuth2PasswordRequestForm
from product.apps.api import ratelimit
from product.config import ProductEnv
from .deps import get_current_user
from sqlalchemy.ext.asyncio import AsyncSession
from product.db.session import get_session
from .schemas import (ChangePasswordIn, DeleteAccountIn, ForgotPasswordIn, RegisterIn, ResetPasswordIn, TokenOut,
                      UserOut)
from .security import create_access_token
from . import account, service

router = APIRouter(prefix="/auth", tags=["auth"])

# Register
@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(data: RegisterIn, request: Request, session: AsyncSession = Depends(get_session)):
    # Chỉ đếm lần tạo THÀNH CÔNG: người thật nhập sai form / trùng email vài lần không bị chặn, bot tạo hàng loạt thì bị
    ip = ratelimit.client_ip(request)
    ratelimit.check(ratelimit.REGISTER_PER_IP, ip, record=False, message=ratelimit.REGISTER_LIMIT_MESSAGE)
    try:
        user = await service.register(session, data)
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    ratelimit.REGISTER_PER_IP.add(ip)
    return user

# Login
@router.post("/login", response_model=TokenOut)
async def login(request: Request, form: OAuth2PasswordRequestForm = Depends(),
                session: AsyncSession = Depends(get_session)):
    from .schemas import LoginIn
    ip, email = ratelimit.client_ip(request), (form.username or "").strip().lower()
    ratelimit.check(ratelimit.LOGIN_PER_IP, ip)
    # Đã sai quá nhiều lần → từ chối TRƯỚC khi kiểm mật khẩu (kể cả mật khẩu đúng), không thì vẫn dò tiếp được
    ratelimit.check(ratelimit.LOGIN_FAIL_PER_EMAIL_IP, f"{email}|{ip}", record=False)
    # Tài khoản demo có mật khẩu công khai: không có gì để dò, và khoá theo email thì một người nhập sai
    # 20 lần là khoá tất cả người thử → chỉ giữ giới hạn theo email+IP và theo IP
    demo = ProductEnv().is_demo(email)
    if not demo:
        ratelimit.check(ratelimit.LOGIN_FAIL_PER_EMAIL, email, record=False)
    try:
        token = await service.login(session, LoginIn(email=form.username, password=form.password))
    except ValueError as e:
        ratelimit.LOGIN_FAIL_PER_EMAIL_IP.add(f"{email}|{ip}")
        if not demo:
            ratelimit.LOGIN_FAIL_PER_EMAIL.add(email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e))
    ratelimit.LOGIN_FAIL_PER_EMAIL_IP.reset(f"{email}|{ip}")
    return TokenOut(access_token=token)

# Get me
@router.get("/me", response_model=UserOut)
async def me(user=Depends(get_current_user)):
    return user


def _account_error(e: Exception, user_id=None) -> HTTPException:
    if isinstance(e, account.Forbidden):
        return HTTPException(status.HTTP_403_FORBIDDEN, str(e))
    if isinstance(e, account.Busy):
        return HTTPException(status.HTTP_409_CONFLICT, str(e))
    if isinstance(e, account.MailDisabled):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))
    if user_id is not None:                      # nhập sai mật khẩu / email xác nhận: tính vào giới hạn
        ratelimit.ACCOUNT_FAIL_PER_USER.add(str(user_id))
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.post("/password", response_model=TokenOut)
async def change_password(data: ChangePasswordIn, user=Depends(get_current_user),
                          session: AsyncSession = Depends(get_session)):
    """Đổi mật khẩu (cần mật khẩu hiện tại), hoặc đặt mật khẩu lần đầu cho tài khoản chỉ dùng Google/Facebook.
    Mọi phiên đăng nhập khác bị đăng xuất; trả token mới để phiên hiện tại tiếp tục."""
    ratelimit.check(ratelimit.ACCOUNT_FAIL_PER_USER, str(user.id), record=False)
    try:
        await account.change_password(session, user, data.current_password, data.new_password)
    except (account.Forbidden, account.WrongCredential) as e:
        raise _account_error(e, user.id if isinstance(e, account.WrongCredential) else None)
    return TokenOut(access_token=create_access_token(str(user.id), user.password_hash))


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(data: ForgotPasswordIn, request: Request, session: AsyncSession = Depends(get_session)):
    """Luôn trả cùng một câu (không cho biết email có tài khoản hay không)."""
    email = str(data.email).strip().lower()
    ratelimit.check(ratelimit.FORGOT_PER_IP, ratelimit.client_ip(request), message="Bạn đã yêu cầu quá nhiều lần.")
    ratelimit.check(ratelimit.FORGOT_PER_EMAIL, email, message="Email này đã được yêu cầu đặt lại nhiều lần.")
    try:
        await account.request_reset(session, email)
    except account.MailDisabled as e:
        raise _account_error(e)
    return {"detail": "Nếu email này có tài khoản AURELIA, bạn sẽ nhận được link đặt lại mật khẩu trong vài phút. "
                      "Nhớ xem cả thư mục Spam."}


@router.post("/password/reset", response_model=TokenOut)
async def reset_password(data: ResetPasswordIn, request: Request, session: AsyncSession = Depends(get_session)):
    """Đặt mật khẩu mới bằng token trong email; thành công thì đăng nhập luôn."""
    ratelimit.check(ratelimit.RESET_PER_IP, ratelimit.client_ip(request))
    try:
        user = await account.reset_password(session, data.token, data.new_password)
    except account.WrongCredential as e:
        raise _account_error(e)
    return TokenOut(access_token=create_access_token(str(user.id), user.password_hash))


@router.post("/delete-account", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(data: DeleteAccountIn, user=Depends(get_current_user),
                         session: AsyncSession = Depends(get_session)):
    ratelimit.check(ratelimit.ACCOUNT_FAIL_PER_USER, str(user.id), record=False)
    try:
        await account.delete_account(session, user, data.password, data.confirm_email)
    except (account.Forbidden, account.WrongCredential, account.Busy) as e:
        raise _account_error(e, user.id if isinstance(e, account.WrongCredential) else None)