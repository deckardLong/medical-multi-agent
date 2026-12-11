from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import SecretStr, field_validator

class ProductEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="PRODUCT_", extra="ignore")
    database_url: str = "postgresql+asyncpg://user:pass@localhost:5432/product"
    # Origin frontend được gọi API từ trình duyệt, cách nhau dấu phẩy (vd "https://aurelia.vercel.app").
    # Trống = không bật CORS (dev dùng Vite proxy cùng origin).
    cors_origins: str = ""
    jwt_secret: str = "change-me"
    jwt_expire_minutes: int = 60 * 24
    # Địa chỉ web (frontend) để tạo link trong email "Quên mật khẩu". Trống = origin đầu tiên của cors_origins.
    web_url: str = ""
    password_reset_minutes: int = 30
    # Giới hạn tần suất /auth/login và /auth/social/* (apps/api/ratelimit.py). Chỉ tắt khi chạy test tải.
    rate_limit_enabled: bool = True
    # Chat (apps/api/chat/jobs.py): model chạy trên CPU nên giới hạn tải để một người không chiếm hết máy.
    chat_concurrency: int = 2             # số câu hỏi được xử lý cùng lúc; các câu sau xếp hàng
    chat_queue_max: int = 10              # tổng số câu đang xử lý + đang xếp hàng; vượt → 503 "hệ thống đang bận"
    chat_per_hour: int = 20               # số câu hỏi mỗi người mỗi giờ (tài khoản demo: tính theo người + IP)
    chat_max_chars: int = 2000            # độ dài tối đa một câu hỏi
    register_per_hour: int = 5            # số tài khoản tạo mới mỗi IP mỗi giờ (/auth/register)

    # Tài khoản dùng thử chung (mật khẩu công khai trong README). Với email này: không gắn Google/Facebook được,
    # không bị khoá theo email khi người khác cố tình nhập sai, không gửi email nhắc lịch. Trống = không có.
    demo_email: str = ""
    # Giờ (HH:MM, theo timezone) dọn tài khoản demo về trạng thái ban đầu mỗi ngày (auth/demo.py). Trống = không dọn.
    demo_reset_at: str = "03:00"

    def is_demo(self, email: str | None) -> bool:
        return bool(self.demo_email) and (email or "").strip().lower() == self.demo_email.strip().lower()

    # ======= LLM Model =======
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen2.5:7b-instruct"

    # Lưới an toàn thứ hai sau các guard regex (chat/safety_guard.py): model phân loại chạy trên cùng Ollama.
    # Trống = tắt. Chưa `ollama pull` model → tự bỏ qua (fail-open), ghi cảnh báo vào log.
    safety_model: str = "llama-guard3:1b"
    safety_timeout_seconds: float = 20
    # Câu bị model phân loại báo nguy hại → hỏi lại model chat (llm_model) trước khi chặn; tắt = tin thẳng model phân loại
    safety_confirm: bool = True

    tavily_api_key: str = ""
    vlm_model: str = "qwen2.5vl:7b"
    # Model VLM cho agent vlm_transcribe; nên khác vlm_model để 2 lần đọc không sai cùng kiểu. Trống = dùng vlm_model
    vlm_transcribe_model: str | None = None
    storage_dir: str = "storage"
    timezone: str = "Asia/Ho_Chi_Minh"

    # ======= SMTP =======
    smtp_host: str | None = None          # None: job tự tắt, log cảnh báo — giống cách xử lý tavily_api_key
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "no-reply@example.com"

    reminder_lead_minutes: int = 60       # nhắc trước bao nhiêu phút
    reminder_scan_interval_minutes: int = 5

     # ======= OAuth =======
    google_client_ids: list[str] = []          # web, Android, iOS mỗi nền tảng có một client ID riêng
    facebook_app_id: str | None = None
    facebook_app_secret: SecretStr | None = None

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, v: str) -> str:
        # Render/Heroku cấp URL dạng postgres:// hoặc postgresql:// → app cần driver asyncpg
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+asyncpg://" + v[len(prefix):]
        return v

    @property
    def public_web_url(self) -> str:
        first = next((o.strip() for o in self.cors_origins.split(",") if o.strip()), "")
        return (self.web_url or first or "http://localhost:5173").rstrip("/")

    @property
    def sync_database_url(self) -> str:
        """Cùng database, driver psycopg2 cho Alembic (migration chạy đồng bộ)."""
        return self.database_url.replace("+asyncpg", "+psycopg2", 1)
