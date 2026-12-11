import hashlib
from datetime import datetime, timedelta, timezone
from passlib.context import CryptContext
from jose import jwt
from product.config import ProductEnv

env = ProductEnv()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(raw: str) -> str:
    return pwd_context.hash(raw)

def verify_password(raw: str, hashed: str) -> bool:
    return pwd_context.verify(raw, hashed)

def password_version(password_hash: str | None) -> str:
    """Dấu vân tay ngắn của mật khẩu hiện tại (không lộ gì về mật khẩu: băm lại chuỗi bcrypt)."""
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:12]

def create_access_token(user_id: str, password_hash: str | None = None) -> str:
    """"pv" gắn token với mật khẩu lúc đăng nhập: đổi / đặt lại mật khẩu thì mọi token cũ (kể cả của người đã chiếm
    được tài khoản) hết hiệu lực ngay, không phải chờ hết hạn."""
    expire = datetime.now(timezone.utc) + timedelta(minutes=env.jwt_expire_minutes)
    payload = {
        "sub": user_id,
        "exp": expire,
        "pv": password_version(password_hash),
    }
    return jwt.encode(payload, env.jwt_secret, algorithm="HS256")

def decode_access_token(token: str) -> dict:
    return jwt.decode(token, env.jwt_secret, algorithms=["HS256"])