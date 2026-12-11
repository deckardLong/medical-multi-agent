# Entry point

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from product.apps.api.auth.router import router as auth_router
from product.apps.api.members.router import router as members_router
from .chat.router import router as chat_router
from .documents.router import router as documents_router
from .records.router import router as records_router
from .calendar.router import router as calendar_router
from .dashboard.router import router as dashboard_router
import logging
from contextlib import asynccontextmanager
from product.config import ProductEnv
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from .calendar.reminders import scan_and_send
from .auth.social.router import router as social_router
from .auth import demo
from .memory.router import router as memory_router
from .chat import safety_guard
import asyncio

env = ProductEnv()
log = logging.getLogger(__name__)
scheduler = AsyncIOScheduler(timezone=str(env.timezone))


@asynccontextmanager
async def lifespan(_: FastAPI):
    if env.smtp_host:
        # max_instances=1 + coalesce: lượt quét chậm (SMTP treo) không bị chồng lượt mới lên
        scheduler.add_job(scan_and_send, "interval", minutes=env.reminder_scan_interval_minutes, id="reminders",
                          max_instances=1, coalesce=True, replace_existing=True)
    else:
        log.warning("Chưa cấu hình PRODUCT_SMTP_HOST — tắt job nhắc lịch qua email.")
    if env.demo_email and env.demo_reset_at:
        hour, minute = (int(x) for x in env.demo_reset_at.split(":"))
        # misfire_grace_time: máy ngủ đúng giờ dọn thì dọn bù khi thức dậy (trong 6 giờ), không bỏ cả đêm
        scheduler.add_job(demo.nightly_reset, "cron", hour=hour, minute=minute, id="demo_reset",
                          max_instances=1, coalesce=True, misfire_grace_time=6 * 3600, replace_existing=True)
    if scheduler.get_jobs():
        scheduler.start()
        log.info("job nền: %s", ", ".join(f"{j.id} (lần tới {j.next_run_time:%Y-%m-%d %H:%M})"
                                          for j in scheduler.get_jobs()))
    # Nạp model phân loại an toàn ở nền (không chặn khởi động; /health trả lời ngay)
    warm = asyncio.create_task(safety_guard.warm_up())
    yield
    warm.cancel()
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(title="AURELIA API", description="Trợ lý sức khoẻ gia đình — Assisted Understanding & Reasoning "
              "for Evidence-based Life & Integrated Assistance", lifespan=lifespan)
if origins := [o.strip().rstrip("/") for o in env.cors_origins.split(",") if o.strip()]:
    # Frontend ở domain khác (Vercel) gọi thẳng API. Xác thực bằng header Bearer, không dùng cookie.
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"],
                       allow_credentials=False, max_age=600)


@app.get("/health", include_in_schema=False)
async def health():
    """Render health check: không chạm DB/model để không báo lỗi giả khi model đang nạp."""
    return {"status": "ok"}


app.include_router(auth_router)
app.include_router(members_router)
app.include_router(chat_router)
app.include_router(documents_router)
app.include_router(records_router)
app.include_router(calendar_router)
app.include_router(dashboard_router)
app.include_router(social_router)
app.include_router(memory_router)
