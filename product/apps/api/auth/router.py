from fastapi import Depends, HTTPException, Request, status, APIRouter
from fastapi.security import OAuth2PasswordRequestForm
from product.apps.api import ratelimit
from product.config import ProductEnv
from .deps import get_current_user
from sqlalchemy.ext.asyncio import AsyncSession
from product.db.session import get_session
from .schemas import RegisterIn, TokenOut, UserOut
from . import service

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