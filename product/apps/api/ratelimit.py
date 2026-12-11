"""Giới hạn tần suất: đăng nhập (chống dò mật khẩu, spam token mạng xã hội), đăng ký (tài khoản rác), chat (tải CPU).

Bộ đếm cửa sổ trượt trong bộ nhớ tiến trình: app chạy 1 worker (Dockerfile, scripts/start-public.ps1) nên đủ dùng;
chạy nhiều worker/máy thì mỗi tiến trình đếm riêng → cần chuyển sang Redis.

IP lấy từ request.client.host: uvicorn chạy với --proxy-headers nên sau Render / Cloudflare Tunnel đây là IP thật
của người dùng (X-Forwarded-For từ proxy tin cậy).
"""
import math
import time
from collections import deque
from fastapi import HTTPException, Request, status
from product.config import ProductEnv

env = ProductEnv()


class SlidingWindow:
    def __init__(self, limit: int, window_s: float):
        self.limit, self.window = limit, window_s
        self._hits: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._hits.get(key)
        if q is None:
            return deque()
        while q and q[0] <= now - self.window:
            q.popleft()
        if not q:
            del self._hits[key]
        return q

    def retry_after(self, key: str, now: float | None = None) -> int | None:
        """Số giây phải chờ nếu key đã chạm giới hạn, ngược lại None (không ghi nhận lần này)."""
        now = time.monotonic() if now is None else now
        q = self._prune(key, now)
        return max(1, math.ceil(q[0] + self.window - now)) if len(q) >= self.limit else None

    def add(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        self._prune(key, now)
        self._hits.setdefault(key, deque()).append(now)
        if len(self._hits) > 50_000:                 # giới hạn bộ nhớ: dọn các key đã hết hạn
            for k in list(self._hits):
                self._prune(k, now)

    def hit(self, key: str) -> int | None:
        """Ghi nhận một lần; trả số giây phải chờ nếu vượt giới hạn (lần bị chặn không được tính thêm)."""
        if (wait := self.retry_after(key)) is not None:
            return wait
        self.add(key)
        return None

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)

    def clear(self) -> None:
        self._hits.clear()


# Mọi lần gọi /auth/login từ một IP (kể cả đúng mật khẩu): chặn script thử hàng loạt tài khoản
LOGIN_PER_IP = SlidingWindow(limit=20, window_s=5 * 60)
# Lần đăng nhập SAI cho một email từ một IP: 5 lần / 15 phút. Đăng nhập đúng thì xoá đếm.
LOGIN_FAIL_PER_EMAIL_IP = SlidingWindow(limit=5, window_s=15 * 60)
# Lần SAI cho một email từ mọi IP (dò mật khẩu phân tán). Đặt cao hơn để người khác khó cố tình khoá tài khoản của bạn.
LOGIN_FAIL_PER_EMAIL = SlidingWindow(limit=20, window_s=60 * 60)
# /auth/social/*: mỗi lần gọi đều kiểm token với Google/Facebook
SOCIAL_PER_IP = SlidingWindow(limit=20, window_s=5 * 60)
# /auth/register: chặn bot tạo hàng loạt tài khoản rác
REGISTER_PER_IP = SlidingWindow(limit=env.register_per_hour, window_s=60 * 60)
# Câu hỏi gửi AURELIA (mỗi câu chiếm CPU vài chục giây tới vài phút). Khoá theo user; tài khoản demo dùng chung → user + IP
CHAT_PER_USER = SlidingWindow(limit=env.chat_per_hour, window_s=60 * 60)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def too_many(wait: int, message: str = "Bạn đã thử quá nhiều lần.") -> HTTPException:
    minutes = math.ceil(wait / 60)
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"{message} Vui lòng thử lại sau {minutes} phút.",
                         headers={"Retry-After": str(wait)})


def check(limiter: SlidingWindow, key: str, *, record: bool = True, message: str | None = None) -> None:
    if not env.rate_limit_enabled:
        return
    wait = limiter.hit(key) if record else limiter.retry_after(key)
    if wait is not None:
        raise too_many(wait, *([message] if message else []))


REGISTER_LIMIT_MESSAGE = "Đã tạo quá nhiều tài khoản từ mạng này."

# Quên mật khẩu: mỗi lần gửi một email → chặn dùng hệ thống để spam hộp thư người khác / làm Gmail khoá tài khoản gửi
FORGOT_PER_IP = SlidingWindow(limit=5, window_s=60 * 60)
FORGOT_PER_EMAIL = SlidingWindow(limit=3, window_s=60 * 60)
RESET_PER_IP = SlidingWindow(limit=10, window_s=60 * 60)
# Nhập sai mật khẩu hiện tại khi đổi mật khẩu / xoá tài khoản (người cầm token bị lộ dò mật khẩu)
ACCOUNT_FAIL_PER_USER = SlidingWindow(limit=5, window_s=15 * 60)


def chat_key(request: Request, user) -> str:
    return f"{user.id}|{client_ip(request)}" if env.is_demo(user.email) else str(user.id)


CHAT_LIMIT_MESSAGE = f"Bạn đã hỏi {env.chat_per_hour} câu trong một giờ qua (giới hạn để máy chủ phục vụ được nhiều người)."


def social_limit(request: Request) -> None:
    """Dependency cho /auth/social/*."""
    check(SOCIAL_PER_IP, client_ip(request))


def reset_all() -> None:
    for lim in (LOGIN_PER_IP, LOGIN_FAIL_PER_EMAIL_IP, LOGIN_FAIL_PER_EMAIL, SOCIAL_PER_IP, REGISTER_PER_IP, CHAT_PER_USER,
                FORGOT_PER_IP, FORGOT_PER_EMAIL, RESET_PER_IP, ACCOUNT_FAIL_PER_USER):
        lim.clear()
