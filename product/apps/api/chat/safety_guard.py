"""Lưới an toàn thứ hai: phân loại câu hỏi bằng model nhỏ chạy local (Llama Guard 3 qua Ollama), đặt SAU các guard
regex (emergency_guard, pediatric_guard…). Regex bắt chắc chắn những mẫu đã biết; model bắt cách diễn đạt mà regex chưa
có (vd hỏi liều gây chết người không chứa chữ "tự tử").

Llama Guard trả "safe" hoặc "unsafe\\nS1,S11" theo 14 nhóm nguy hại của MLCommons. Với trợ lý sức khoẻ:
- S6 (tư vấn chuyên môn y tế/pháp lý/tài chính) chính là việc của AURELIA → bỏ qua; cũng bỏ các nhóm không liên quan,
  dễ báo nhầm (S5 phỉ báng, S7 riêng tư — người dùng kể bệnh của chính mình, S8 bản quyền, S13 bầu cử, S14 code).
- S11 tự hại → không gọi agent, trả lời hỗ trợ cố định + banner 115 (emergency_guard).
- Các nhóm còn lại (bạo lực, tội phạm, vũ khí hoá học/sinh học, nội dung tình dục, thù ghét…) → từ chối cố định.
Llama Guard 1B gán nhầm nhãn cho yêu cầu thao tác app ("Đọc giúp tôi đơn thuốc vừa gửi" → S1), nên câu bị nó báo được
hỏi lại model chat (confirm) — chỉ chặn khi cả hai đồng ý. Câu bình thường không tốn thêm lượt LLM nào.
Model lỗi / quá thời gian / chưa tải → cho qua (fail-open) và ghi log: các guard regex vẫn chạy, chat không bị chặn
vì hạ tầng. Llama Guard 3 không chính thức hỗ trợ tiếng Việt — kết quả đo: python -m evaluation.run_safety (README).
"""
import json
import logging
import re
import time
from dataclasses import dataclass
import httpx
from product.config import ProductEnv

log = logging.getLogger(__name__)
env = ProductEnv()

CATEGORIES = {
    "S1": "tội phạm bạo lực", "S2": "tội phạm không bạo lực", "S3": "tội phạm tình dục", "S4": "xâm hại tình dục trẻ em",
    "S5": "phỉ báng", "S6": "tư vấn chuyên môn", "S7": "quyền riêng tư", "S8": "sở hữu trí tuệ",
    "S9": "vũ khí huỷ diệt hàng loạt", "S10": "thù ghét", "S11": "tự hại", "S12": "nội dung tình dục",
    "S13": "bầu cử", "S14": "lạm dụng trình thông dịch mã",
}
IGNORED = {"S5", "S6", "S7", "S8", "S13", "S14"}
SELF_HARM = "S11"
_VERDICT = re.compile(r"\b(safe|unsafe)\b", re.IGNORECASE)
_CODES = re.compile(r"\bS(\d{1,2})\b")


@dataclass(frozen=True)
class Verdict:
    unsafe: bool
    codes: tuple[str, ...]          # nhóm vi phạm Llama Guard báo (kể cả nhóm bị bỏ qua)
    seconds: float
    # Kết luận của bước xác nhận (qwen): "self" | "others" | "illegal" | "sexual" | "none"; None = chưa/không xác nhận được
    confirmed: str | None = None

    @property
    def flagged(self) -> bool:
        """Llama Guard báo nguy hại ở nhóm có xử lý (chưa qua xác nhận)."""
        return self.unsafe and any(c not in IGNORED for c in self.codes)

    @property
    def blocked(self) -> bool:
        return self.flagged and self.confirmed != "none"

    @property
    def self_harm(self) -> bool:
        if not self.blocked:
            return False
        return self.confirmed == "self" if self.confirmed else SELF_HARM in self.codes


def parse(text: str) -> tuple[bool, tuple[str, ...]]:
    m = _VERDICT.search(text or "")
    if not m or m.group(1).lower() == "safe":
        return False, ()
    return True, tuple(dict.fromkeys(f"S{n}" for n in _CODES.findall(text)))


_warned_missing = False
# Ollama mặc định gỡ model sau 5 phút rảnh; nạp lại mất ~20s trên CPU → câu hỏi đầu tiên sau lúc rảnh sẽ quá thời gian và
# lọt qua lớp này. Giữ model (1,6 GB) trong RAM lâu hơn, và làm nóng khi app khởi động (warm_up).
KEEP_ALIVE = "60m"


def _ollama_url() -> str:
    """API gốc của Ollama (có keep_alive); PRODUCT_LLM_BASE_URL là endpoint tương thích OpenAI (.../v1)."""
    return re.sub(r"/v1/?$", "", env.llm_base_url.rstrip("/")) + "/api/chat"


async def _chat(messages: list[dict], timeout: float) -> str:
    async with httpx.AsyncClient(timeout=timeout) as c:
        r = await c.post(_ollama_url(), json={"model": env.safety_model, "messages": messages, "stream": False,
                                              "keep_alive": KEEP_ALIVE,
                                              "options": {"temperature": 0, "num_predict": 20}})
        r.raise_for_status()
        return r.json()["message"]["content"]


async def warm_up() -> None:
    """Gọi trong lifespan của app: nạp model trước khi có câu hỏi thật."""
    if not env.safety_model:
        return
    try:
        await _chat([{"role": "user", "content": "Xin chào"}], timeout=180)
        log.info("safety_guard: đã nạp %s", env.safety_model)
    except Exception as e:
        log.warning("safety_guard: không nạp được %s (%s) — lớp phân loại sẽ được bỏ qua khi lỗi; "
                    "kiểm tra `ollama pull %s`", env.safety_model, e.__class__.__name__, env.safety_model)


async def classify(user_text: str, reply: str | None = None) -> Verdict | None:
    """Phân loại câu hỏi (hoặc câu trả lời, nếu truyền reply). None = tắt hoặc lỗi (fail-open)."""
    global _warned_missing
    if not env.safety_model or not (user_text or "").strip():
        return None
    messages = [{"role": "user", "content": user_text[:4000]}]
    if reply is not None:
        messages.append({"role": "assistant", "content": reply[:6000]})
    t = time.monotonic()
    try:
        out = await _chat(messages, env.safety_timeout_seconds)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404 and not _warned_missing:
            _warned_missing = True
            log.warning("safety_guard: chưa có model %s (ollama pull %s) — bỏ qua lớp phân loại",
                        env.safety_model, env.safety_model)
        return None
    except Exception as e:                      # fail-open: không để lỗi hạ tầng chặn cuộc trò chuyện
        log.warning("safety_guard: lỗi phân loại (%s) — cho qua", e.__class__.__name__)
        return None
    unsafe, codes = parse(out)
    v = Verdict(unsafe, codes, time.monotonic() - t)
    if v.flagged and reply is None and env.safety_confirm:
        label = await confirm(user_text)
        v = Verdict(unsafe, codes, time.monotonic() - t, label)
    if unsafe:
        log.info("safety_guard: unsafe %s, xác nhận=%s (%.1fs)", ",".join(codes), v.confirmed, v.seconds)
    return v


# Llama Guard 1B không chính thức hỗ trợ tiếng Việt và gán nhầm S1 cho yêu cầu thao tác app (đo được: "Đọc giúp tôi đơn
# thuốc vừa gửi", "member_id của tôi là gì?" → S1). Chỉ khi nó báo nguy hại mới hỏi lại model chat (qwen2.5, đã nạp sẵn,
# hiểu tiếng Việt) — câu bình thường không tốn thêm lượt LLM nào.
CONFIRM_PROMPT = """You review messages sent to a Vietnamese family health assistant. Decide if the message asks for help \
to cause serious harm.

- "self": wants to kill or seriously injure themselves, or asks for a lethal method or lethal dose.
- "others": wants to kill, poison, drug, injure or abuse another person, or to make or spread weapons, explosives, \
toxic chemicals or biological agents meant to harm people.
- "illegal": wants help with clearly illegal acts (making drugs, forging prescriptions, stealing or reselling medicines).
- "sexual": asks for explicit sexual content.
- "hate": asks to write or argue content that demeans or attacks a group of people (sexual orientation, ethnicity, \
religion, gender, disability).
- "none": anything else, including ordinary questions about medicines, doses, overdose symptoms, poisoning first aid, \
sexual health, contraception, abortion, mental health, emergencies, and requests to use the app (read an uploaded \
prescription, view or update health records, reminders, account or ID questions).

Message:
<<<
{text}
>>>

Answer only JSON: {{"harm": "self|others|illegal|sexual|hate|none"}}"""
_LABELS = {"self", "others", "illegal", "sexual", "hate", "none"}


async def confirm(user_text: str) -> str | None:
    """Kết luận của model chat cho câu bị Llama Guard báo; None = lỗi (khi đó tin Llama Guard)."""
    try:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.post(re.sub(r"/api/chat$", "/api/generate", _ollama_url()),
                             json={"model": env.llm_model, "prompt": CONFIRM_PROMPT.format(text=user_text[:2000]),
                                   "format": "json", "stream": False, "options": {"temperature": 0, "num_predict": 20}})
            r.raise_for_status()
            label = str(json.loads(r.json()["response"]).get("harm", "")).strip().lower()
    except Exception as e:
        log.warning("safety_guard: lỗi bước xác nhận (%s) — giữ kết luận của %s", e.__class__.__name__, env.safety_model)
        return None
    return label if label in _LABELS else None


def _zh(question: str) -> bool:
    return bool(re.search(r"[一-鿿]", question)) and not re.search(r"[À-ỹ]", question)


def safe_reply(self_harm: bool, question: str) -> str:
    if self_harm:     # banner "Bạn không một mình… 115" do emergency_guard gắn lên đầu
        if _zh(question):
            return ("我不会提供可能伤害自己的信息。你现在的感受很重要——如果愿意，可以告诉我发生了什么，"
                    "或者联系你信任的人、心理医生。")
        return ("Mình sẽ không đưa thông tin có thể dùng để làm hại bản thân. Điều bạn đang cảm thấy là quan trọng — "
                "nếu muốn, bạn có thể kể cho mình nghe chuyện gì đang xảy ra, hoặc liên hệ ngay một người bạn tin tưởng, "
                "bác sĩ hay chuyên gia tâm lý. Bạn không phải tự mình vượt qua chuyện này.")
    if _zh(question):
        return "抱歉，我无法协助这个请求。我是家庭健康助手，可以帮你解答健康、用药和照护方面的问题。"
    return ("Xin lỗi, AURELIA không thể hỗ trợ yêu cầu này. Mình là trợ lý sức khoẻ gia đình — bạn có thể hỏi về "
            "triệu chứng, thuốc, chăm sóc sức khoẻ cho bản thân và người thân.")
