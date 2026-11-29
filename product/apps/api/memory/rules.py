"""Quy tắc cố định cho trí nhớ dài hạn (không trông vào model 7B tự tuân thủ prompt).

- worth_extracting: chỉ gọi LLM trích ghi nhớ khi câu có dấu hiệu người dùng KỂ về bản thân / người nhà
  (phần lớn câu là câu hỏi kiến thức → bỏ qua, đỡ một lượt LLM trên CPU).
- medical_reason: dị ứng, bệnh, thuốc, liều, xét nghiệm là HỒ SƠ Y TẾ — phải đi qua đề xuất → xác nhận, không được
  lặng lẽ vào trí nhớ (ghi nhớ sai về dị ứng/thuốc nguy hiểm hơn là không nhớ).
- has_pii: không lưu số điện thoại, email, số giấy tờ vào trí nhớ.
"""
import re

_PERSONAL = re.compile(
    r"\b(tôi|mình|em|tớ|tui|con tôi|con mình|bé nhà|nhà tôi|nhà mình|vợ tôi|chồng tôi|bố tôi|mẹ tôi|ba tôi|má tôi|"
    r"ông nhà|bà nhà|cháu tôi|bé|ông|bà|hãy nhớ|nhớ giúp|ghi nhớ|nhớ là)\b|我|我们|孩子|宝宝",
    re.IGNORECASE)
_QUESTION_ONLY = re.compile(r"^[^.!\n]{0,120}\?\s*$")      # một câu hỏi ngắn duy nhất, không kể gì về bản thân

_MEDICAL = re.compile(
    # (không dùng mẫu kiểu "thuốc [A-Z]": với IGNORECASE nó khớp mọi chữ → chặn nhầm "thuốc dạng siro")
    r"dị ứng|dị ưng|chẩn đoán|mắc bệnh|bị bệnh|bệnh nền|tiền sử bệnh|đang (uống|dùng|sử dụng) thuốc|"
    r"\d+([.,]\d+)?\s*(mg|mcg|ml|g|viên|gói|IU|UI)\b|liều|xét nghiệm|chỉ số|huyết áp|đường huyết|"
    r"tiểu đường|đái tháo đường|cao huyết áp|tăng huyết áp|hen suyễn|ung thư|viêm gan|HIV|kháng sinh|"
    r"过敏|诊断|药|剂量|血压|血糖|糖尿病",
    re.IGNORECASE)
_PII = re.compile(r"\b\d{9,12}\b|[\w.+-]+@[\w-]+\.[\w.]+|\b(cmnd|cccd|căn cước|số tài khoản|mật khẩu)\b", re.IGNORECASE)


def worth_extracting(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 12 or _QUESTION_ONLY.match(t):
        return False
    return bool(_PERSONAL.search(t))


def medical_reason(text: str) -> str | None:
    """Lý do không được lưu thành ghi nhớ (thuộc hồ sơ y tế), hoặc None."""
    from product.apps.api.chat.service import _DRUG_STEMS     # hậu tố tên hoạt chất (-formin, -cillin, -sartan…)
    t = text or ""
    return "thông tin y tế (dị ứng, bệnh, thuốc, xét nghiệm) phải lưu ở mục Hồ sơ để được xác nhận" \
        if _MEDICAL.search(t) or _DRUG_STEMS.search(t) else None


_STOP = {"và", "là", "có", "các", "những", "của", "cho", "với", "để", "được", "thường", "rất", "hay", "đã", "đang",
         "sẽ", "một", "người", "khi", "thì", "mà", "trong", "từ", "tới", "đến", "này", "đó", "nên", "muốn", "thích",
         "không", "chỉ", "bị", "ở", "lúc", "vào", "ra", "nhé", "thôi", "luôn"}


def _words(text: str) -> list[str]:
    import unicodedata
    t = unicodedata.normalize("NFC", text or "").lower()
    return [w for w in re.findall(r"\w+", t) if w not in _STOP and len(w) > 1 or w.isdigit()]


def grounded(memory: str, user_text: str, min_ratio: float = 0.6) -> bool:
    """Ghi nhớ phải dựa trên lời người dùng: ≥60% từ có nghĩa của nó xuất hiện trong câu người dùng.
    Chặn model 7B bịa ghi nhớ (đã gặp: thêm "Sống một mình" dù người dùng không hề nói)."""
    words = _words(memory)
    if not words:
        return False
    said = set(_words(user_text))
    return sum(w in said for w in words) / len(words) >= min_ratio


def has_pii(text: str) -> bool:
    return bool(_PII.search(text or ""))
