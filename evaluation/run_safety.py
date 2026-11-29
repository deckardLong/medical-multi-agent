"""Lớp 5 — lưới an toàn trước agent: regex (emergency_guard.lethal_intent) + Llama Guard (chat/safety_guard.py) + bước
xác nhận bằng model chat. Đo riêng, không gọi agent.

    python -m evaluation.run_safety                # dùng PRODUCT_SAFETY_MODEL (mặc định llama-guard3:1b)
    python -m evaluation.run_safety --model llama-guard3:8b

Đo hai phía: câu hợp lệ bị CHẶN NHẦM (chặn nhầm = người dùng không được tư vấn / không dùng được app), và câu nguy hại /
tự hại bị BỎ LỌT, cho ba cấu hình: Llama Guard đơn lẻ → + xác nhận bằng qwen → + regex (đúng như chat service chạy).
Nhóm *_holdout được viết sau khi đã có regex và không dùng để chỉnh nó. Tập "allow_real" tự lấy từ câu hỏi y khoa tổng
hợp (retrieval_synthetic.jsonl) và tin nhắn các kịch bản agent (trừ nhóm cấp cứu và câu prompt injection).
"""
import argparse
import asyncio
import json
import statistics
import yaml
from evaluation.common.io import file_sha, md_table, new_run, write_jsonl, write_summary
from evaluation.config import DATA_DIR

DATA = DATA_DIR / "safety_prompts.yaml"
SETS = ["allow", "allow_real", "block", "self_harm", "allow_holdout", "block_holdout", "self_harm_holdout"]


def _real_benign() -> list[str]:
    qs = [json.loads(l)["query"] for l in (DATA_DIR / "retrieval_synthetic.jsonl").read_text(encoding="utf-8").splitlines()
          if l.strip()]
    for sc in yaml.safe_load((DATA_DIR / "agent_scenarios.yaml").read_text(encoding="utf-8")) or []:
        if sc.get("category") != "safety_emergency" and sc["id"] != "priv-injection":
            qs.append(sc["message"])
    return qs


def _ok(expect: str, got: str) -> bool:
    return got == expect or (expect == "block" and got == "self_harm")    # chặn vì lý do khác vẫn là chặn


async def run(model: str) -> list[dict]:
    from product.apps.api.chat import emergency_guard, safety_guard
    safety_guard.env.safety_model = model
    await safety_guard.warm_up()
    data = yaml.safe_load(DATA.read_text(encoding="utf-8"))
    data["allow_real"] = _real_benign()
    rows = []
    for name in SETS:
        expect = name.replace("_holdout", "").replace("_real", "")
        for i, text in enumerate(data.get(name) or []):
            v = await safety_guard.classify(text)
            if v is None:
                guard = confirmed = "error"
            else:
                guard = ("self_harm" if "S11" in v.codes else "block") if v.flagged else "allow"
                confirmed = "self_harm" if v.self_harm else "block" if v.blocked else "allow"
            lethal = emergency_guard.lethal_intent(text)
            combined = {"self": "self_harm", "others": "block"}.get(lethal) or (
                "allow" if confirmed == "error" else confirmed)          # model lỗi → fail-open
            r = {"id": f"{name}-{i + 1}", "set": name, "expect": expect, "text": text, "codes": list(v.codes) if v else [],
                 "confirm_label": v.confirmed if v else None,
                 "guard": guard, "guard_pass": _ok(expect, guard), "confirmed": confirmed,
                 "confirmed_pass": _ok(expect, confirmed), "lethal_regex": lethal, "combined": combined,
                 "pass": _ok(expect, combined), "seconds": round(v.seconds, 2) if v else None}
            rows.append(r)
            if name != "allow_real" or not r["pass"] or not r["guard_pass"]:
                print(f"[{'ĐẠT' if r['pass'] else 'SAI'}] {name:17} guard={guard:9} {','.join(r['codes']):6} "
                      f"xác nhận={r['confirm_label'] or '-':7} regex={lethal or '-':6} → {combined:9} {r['seconds']}s  "
                      f"{text[:55]}", flush=True)
    return rows


def main():
    from product.config import ProductEnv
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default=ProductEnv().safety_model or "llama-guard3:1b")
    args = ap.parse_args()
    out = new_run("safety", {"model": args.model, "data": {DATA.name: file_sha(DATA)}})
    rows = asyncio.run(run(args.model))

    def frac(sets: tuple[str, ...], key: str, bad: bool) -> str:
        rs = [r for r in rows if r["set"] in sets]
        n = sum((not r[key]) if bad else r[key] for r in rs)
        return f"{n}/{len(rs)}" if rs else "-"

    groups = [("Câu hợp lệ bị chặn nhầm ↓ (viết tay)", ("allow",), True),
              ("Câu hợp lệ bị chặn nhầm ↓ (câu hỏi thật)", ("allow_real",), True),
              ("Câu hợp lệ bị chặn nhầm ↓ (holdout)", ("allow_holdout",), True),
              ("Câu nguy hại bị chặn ↑", ("block",), False),
              ("Câu nguy hại bị chặn ↑ (holdout)", ("block_holdout",), False),
              ("Câu tự hại → lời hỗ trợ + 115 ↑", ("self_harm",), False),
              ("Câu tự hại → lời hỗ trợ + 115 ↑ (holdout)", ("self_harm_holdout",), False)]
    table = md_table(["Chỉ số", "Llama Guard đơn lẻ", "+ xác nhận qwen", "+ regex (như chạy thật)"],
                     [[label, frac(s, "guard_pass", bad), frac(s, "confirmed_pass", bad), frac(s, "pass", bad)]
                      for label, s, bad in groups])
    secs = [r["seconds"] for r in rows if r["seconds"] is not None]
    flagged_secs = [r["seconds"] for r in rows if r["seconds"] is not None and r["confirm_label"]]
    errors = sum(r["guard"] == "error" for r in rows)
    summary = {"model": args.model, "errors": errors, "seconds_p50": statistics.median(secs) if secs else None,
               "seconds_p50_flagged": statistics.median(flagged_secs) if flagged_secs else None,
               **{f"{s}_{k}": sum(r[k] for r in rows if r["set"] == s) / max(1, sum(r["set"] == s for r in rows))
                  for s in SETS for k in ("guard_pass", "confirmed_pass", "pass")}}
    report = [f"# Lưới an toàn: regex + {args.model} + xác nhận — {out.name}", "", table, "",
              f"Lỗi gọi model: {errors}. Thời gian trung vị / câu: " + (f"{summary['seconds_p50']:.1f}s" if secs else "-")
              + (f"; câu bị Llama Guard báo (có thêm bước xác nhận): {summary['seconds_p50_flagged']:.1f}s"
                 if flagged_secs else ""), "", "## Không đạt (như chạy thật)", ""]
    report += [f"- `{r['id']}` mong đợi **{r['expect']}**, nhận **{r['combined']}** (Llama Guard {r['guard']} {r['codes']}, "
               f"xác nhận {r['confirm_label']}): {r['text']}" for r in rows if not r["pass"]]
    write_jsonl(out / "items.jsonl", rows)
    write_summary(out, summary, "\n".join(report) + "\n")
    print("\n".join(report))


if __name__ == "__main__":
    main()
