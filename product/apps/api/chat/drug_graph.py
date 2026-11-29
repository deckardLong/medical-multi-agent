"""Đồ thị nhóm thuốc nhỏ cho cảnh báo dị ứng (dữ liệu: drug_classes.yaml).

Cảnh báo cũ chỉ so chuỗi: hồ sơ ghi "Penicillin" mà người dùng hỏi về "Augmentin" hay "cefuroxim" thì không chuỗi nào
khớp, chỉ còn câu nhắc chung chung ở cuối. Ở đây code tự suy ra:

  Augmentin --chứa--> amoxicillin --thuộc--> penicillin           → DỊ ỨNG (cùng nhóm), không tự dùng
  Zinnat    --chứa--> cefuroxime  --thuộc--> cephalosporin ~chéo~ penicillin → thận trọng

Chỉ dùng để CẢNH BÁO THÊM: thuốc không có trong đồ thị không bao giờ được coi là "an toàn".
"""
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import yaml

_DATA = Path(__file__).with_name("drug_classes.yaml")
_CJK = re.compile(r"[一-鿿]")
MAX_NGRAM = 4


def _ascii(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn").lower()


def _tok(word: str) -> str:
    """Chuẩn hoá chính tả một từ: amoxicillin = amoxicilin, cefuroxime = cefuroxim, sulfamethoxazole = sulfamethoxazol,
    phenytoin = fenitoin. Áp cho cả từ điển và văn bản nên chỉ cần ghi tên INN trong YAML."""
    w = word.replace("ph", "f").replace("th", "t").replace("y", "i")
    w = re.sub(r"(.)\1+", r"\1", w)
    return w[:-1] if len(w) > 4 and w.endswith("e") else w


def _tokens(text: str) -> list[str]:
    return [_tok(w) for w in re.findall(r"[a-z0-9]+", _ascii(text))]


@dataclass(frozen=True)
class Node:
    kind: str           # "group" | "ingredient" | "brand"
    key: str


@dataclass(frozen=True)
class Finding:
    drug: str           # tên hiển thị của thuốc được nhắc tới (vd "Augmentin (amoxicillin + clavulanic acid)")
    allergy: str        # mục dị ứng trong hồ sơ liên quan
    level: str          # "avoid" | "caution"
    reason: str


class DrugGraph:
    def __init__(self, data: dict):
        self.groups: dict[str, dict] = data["groups"]
        self.ingredients: dict[str, dict] = data["ingredients"]
        self.brands: dict[str, list[str]] = data["brands"]
        self.cross: list[dict] = data.get("cross") or []
        self._alias: dict[tuple[str, ...], Node] = {}
        self._cjk: list[tuple[str, Node]] = []
        for key, g in self.groups.items():
            for a in g.get("aliases") or []:
                self._add(a, Node("group", key))
        for key, ing in self.ingredients.items():
            for a in [key, *(ing.get("aliases") or [])]:
                self._add(a, Node("ingredient", key))
        for name, ings in self.brands.items():
            unknown = [i for i in ings if i not in self.ingredients]
            if unknown:
                raise ValueError(f"drug_classes.yaml: biệt dược {name} chứa hoạt chất chưa khai báo: {unknown}")
            self._add(name, Node("brand", name))
        for c in self.cross:
            if c["from"] not in self.groups or c["to"] not in self.groups:
                raise ValueError(f"drug_classes.yaml: quy tắc cross có nhóm chưa khai báo: {c}")

    def _add(self, alias: str, node: Node) -> None:
        if _CJK.search(alias):
            self._cjk.append((alias, node))
        elif toks := tuple(_tokens(alias)):
            self._alias.setdefault(toks, node)

    # ---------- tra cứu ----------
    def find(self, text: str) -> list[Node]:
        """Các thuốc/nhóm được nhắc trong văn bản, theo thứ tự xuất hiện (khớp cụm dài nhất trước, không chồng nhau)."""
        toks, out, i = _tokens(text), [], 0
        while i < len(toks):
            for n in range(min(MAX_NGRAM, len(toks) - i), 0, -1):
                node = self._alias.get(tuple(toks[i:i + n]))
                if node:
                    out.append(node)
                    i += n
                    break
            else:
                i += 1
        out += [node for alias, node in self._cjk if alias in (text or "")]
        return list(dict.fromkeys(out))

    def ingredients_of(self, node: Node) -> set[str]:
        if node.kind == "brand":
            return set(self.brands[node.key])
        return {node.key} if node.kind == "ingredient" else set()

    def _ancestors(self, group: str) -> list[str]:
        out = []
        while group and group not in out:
            out.append(group)
            group = self.groups[group].get("parent")
        return out

    def groups_of(self, node: Node) -> set[str]:
        """Nhóm trực tiếp của thuốc (hoặc chính nhóm đó)."""
        if node.kind == "group":
            return {node.key}
        return {g for i in self.ingredients_of(node) for g in self.ingredients[i].get("groups") or []}

    def closure(self, node: Node) -> set[str]:
        return {a for g in self.groups_of(node) for a in self._ancestors(g)}

    def group_name(self, g: str) -> str:
        return self.groups[g]["name"]

    def display(self, node: Node) -> str:
        if node.kind == "brand":
            return f"{node.key} ({' + '.join(self.brands[node.key])})"
        return node.key if node.kind == "ingredient" else f"nhóm {self.group_name(node.key)}"

    def describe(self, node: Node) -> str:
        """Một dòng sự thật cho agent / entity_guard: "Augmentin: biệt dược chứa amoxicillin + clavulanic acid (nhóm
        penicillin, thuộc beta-lactam)"."""
        groups = sorted(self.closure(node), key=lambda g: len(self._ancestors(g)), reverse=True)
        tail = f" (nhóm {', thuộc '.join(self.group_name(g) for g in groups)})" if groups else ""
        if node.kind == "brand":
            return f"{node.key}: biệt dược chứa {' + '.join(self.brands[node.key])}{tail}"
        if node.kind == "ingredient":
            return f"{node.key}: hoạt chất{tail}"
        return f"{self.group_name(node.key)}: nhóm thuốc{tail}"

    # ---------- đánh giá dị ứng ----------
    def assess(self, allergies: list[str], question: str, reply: str = "") -> list[Finding]:
        """Thuốc được nhắc trong câu hỏi / câu trả lời đụng tới mục dị ứng nào trong hồ sơ.
        Tên NHÓM chỉ tính khi ở câu hỏi ("dùng nhóm cephalosporin được không?"); trong câu trả lời đó thường là lời giải
        thích ("amoxicillin thuộc nhóm penicillin"), không phải thuốc được gợi ý."""
        resolved = [(a, node) for a in allergies for node in self.find(a)]
        if not resolved:
            return []
        allergy_nodes = {node for _, node in resolved}
        drugs = list(dict.fromkeys(self.find(question) + [n for n in self.find(reply) if n.kind != "group"]))
        # "Augmentin (amoxicillin + …)" đã nêu → không liệt kê lại amoxicillin thành dòng riêng
        in_brands = {i for n in drugs if n.kind == "brand" for i in self.brands[n.key]}
        drugs = [n for n in drugs if not (n.kind == "ingredient" and n.key in in_brands)]
        findings: dict[str, Finding] = {}
        for drug in drugs:
            if drug.kind == "group" and drug in allergy_nodes:
                continue                     # câu hỏi nhắc lại chính mục dị ứng ("tôi dị ứng penicillin") — không phải thuốc
            best = None
            for allergy_text, a in resolved:
                f = self._compare(allergy_text, a, drug)
                if f and (best is None or (f.level == "avoid" and best.level != "avoid")):
                    best = f
            if best:
                findings.setdefault(best.drug, best)
        return list(findings.values())

    def _compare(self, allergy_text: str, a: Node, drug: Node) -> Finding | None:
        name = self.display(drug)
        same = self.ingredients_of(a) & self.ingredients_of(drug)
        if same:
            return Finding(name, allergy_text, "avoid", f"chứa {', '.join(sorted(same))} — chính chất có trong hồ sơ dị ứng")
        drug_groups = self.closure(drug)
        if a.kind == "group":
            if a.key in drug_groups:         # dị ứng cả nhóm → mọi thuốc trong nhóm
                return Finding(name, allergy_text, "avoid", f"thuộc nhóm {self.group_name(a.key)}")
            allergy_groups = set(self._ancestors(a.key))
        else:
            leaf = self.groups_of(a)         # dị ứng một hoạt chất → các hoạt chất CÙNG nhóm trực tiếp
            for g in sorted(leaf & drug_groups):
                return Finding(name, allergy_text, self.groups[g].get("policy", "caution"),
                               f"cùng nhóm {self.group_name(g)} với {allergy_text}")
            allergy_groups = {x for g in leaf for x in self._ancestors(g)}
        for rule in self.cross:
            if rule["from"] in allergy_groups and rule["to"] in drug_groups:
                return Finding(name, allergy_text, "caution", f"nhóm {self.group_name(rule['to'])} — {rule['note']}")
        return None


@lru_cache(maxsize=1)
def graph() -> DrugGraph:
    return DrugGraph(yaml.safe_load(_DATA.read_text(encoding="utf-8")))


def banner(findings: list[Finding]) -> str | None:
    """Khối cảnh báo đặt ĐẦU câu trả lời (sau cảnh báo cấp cứu nếu có)."""
    if not findings:
        return None
    allergies = ", ".join(dict.fromkeys(f.allergy for f in findings))
    lines = [f"**⚠ Cảnh báo dị ứng:** hồ sơ ghi nhận bạn DỊ ỨNG với {allergies}."]
    tail = {"avoid": "**KHÔNG tự dùng**", "caution": "chỉ dùng khi bác sĩ đã biết rõ tiền sử dị ứng của bạn"}
    for level in ("avoid", "caution"):
        merged: dict[str, list[str]] = {}             # cùng lý do (vd cùng ghi chú dị ứng chéo) → gộp một dòng
        for f in findings:
            if f.level == level:
                merged.setdefault(f.reason, []).append(f.drug)
        lines += [f"- **{', '.join(names)}**: {reason} → {tail[level]}." for reason, names in merged.items()]
    lines.append("Hãy báo bác sĩ/dược sĩ về dị ứng này để được chọn thuốc thay thế. "
                 "(Nhóm thuốc do AURELIA tự đối chiếu, chỉ để cảnh báo — không thay cho ý kiến chuyên môn.)")
    return "\n".join(lines)


def facts(text: str) -> str | None:
    """Thành phần/nhóm của các thuốc được nhắc trong câu hỏi — đưa cho agent (model 7B không biết Klamentin là
    amoxicillin) và cho entity_guard (biệt dược có trong đồ thị là tên có thật, không phải tên bịa)."""
    g = graph()
    nodes = [n for n in g.find(text) if n.kind != "group"]
    if not nodes:
        return None
    return "Thành phần và nhóm của thuốc được hỏi (từ bảng nhóm thuốc của AURELIA):\n" + \
        "\n".join(f"- {g.describe(n)}" for n in nodes)
