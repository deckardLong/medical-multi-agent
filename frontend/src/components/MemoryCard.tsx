import { useEffect, useState, type FormEvent } from "react";
import { Brain, Plus, X } from "lucide-react";
import { memories } from "../api/endpoints";
import type { MemoryCategory, MemoryItem, UUID } from "../api/types";
import { useAsync } from "../lib/useAsync";
import { useToast } from "../state/ToastContext";
import { Badge, Button, Card, Skeleton } from "./ui";
import s from "./MemoryCard.module.css";

const CATEGORY: Record<MemoryCategory, string> = {
  lifestyle: "Lối sống", preference: "Sở thích", context: "Hoàn cảnh", goal: "Mục tiêu",
};

/**
 * Trí nhớ dài hạn của AURELIA về thành viên đang xem: người dùng thấy AURELIA nhớ gì, xoá từng mục, xoá hết, tự thêm.
 * refreshKey đổi sau mỗi câu trả lời: ghi nhớ được trích NỀN sau khi trả lời, nên tải lại vài lần trong ~30 giây.
 */
export function MemoryCard({ memberId, canWrite, refreshKey }: { memberId: UUID; canWrite: boolean; refreshKey: number }) {
  const toast = useToast();
  const list = useAsync(() => memories.list(memberId), [memberId]);
  const [text, setText] = useState("");
  const [adding, setAdding] = useState(false);
  const [armedClear, setArmedClear] = useState(false);

  useEffect(() => {
    if (!refreshKey) return;
    const ts = [6000, 15000, 30000, 60000, 90000].map((ms) => setTimeout(() => list.reload(), ms));
    return () => ts.forEach(clearTimeout);
  }, [refreshKey]);                                    // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!armedClear) return;
    const t = setTimeout(() => setArmedClear(false), 3000);
    return () => clearTimeout(t);
  }, [armedClear]);

  async function add(e: FormEvent) {
    e.preventDefault();
    const content = text.trim();
    if (!content) return;
    setAdding(true);
    try {
      await memories.add(memberId, content);
      setText("");
      await list.reload();
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setAdding(false);
    }
  }

  async function remove(m: MemoryItem) {
    list.setData((xs) => (xs ?? []).filter((x) => x.id !== m.id));      // ẩn ngay, lỗi thì tải lại
    try { await memories.remove(memberId, m.id); } catch (err) { toast.error((err as Error).message); list.reload(); }
  }

  async function clearAll() {
    if (!armedClear) { setArmedClear(true); return; }
    setArmedClear(false);
    try { await memories.clear(memberId); await list.reload(); toast.success("Đã xoá toàn bộ ghi nhớ"); }
    catch (err) { toast.error((err as Error).message); }
  }

  const items = list.data ?? [];
  return (
    <Card>
      <div className={s.head}>
        <span className={s.title}><Brain size={16} aria-hidden />AURELIA ghi nhớ</span>
        {canWrite && items.length > 0 && (
          <button type="button" className={`${s.clear} ${armedClear ? s.armed : ""}`} onClick={clearAll}>
            {armedClear ? "Xoá hết?" : "Xoá tất cả"}
          </button>
        )}
      </div>
      <p className={s.hint}>
        Thói quen, sở thích, hoàn cảnh bạn kể sẽ được nhớ cho các lần sau. Dị ứng, bệnh, thuốc không lưu ở đây mà ở mục Hồ sơ.
      </p>
      {list.loading && !list.data ? <Skeleton h={60} /> : (
        <ul className={s.list}>
          {items.length === 0 && <li className={s.empty}>Chưa có ghi nhớ nào.</li>}
          {items.map((m) => (
            <li key={m.id} className={s.item}>
              <Badge tone={m.source === "manual" ? "info" : "success"}>{CATEGORY[m.category]}</Badge>
              <span className={s.text} title={m.source === "manual" ? "Bạn tự thêm" : "AURELIA ghi nhớ từ cuộc trò chuyện"}>
                {m.content}
              </span>
              {canWrite && (
                <button type="button" className={s.del} onClick={() => remove(m)} aria-label={`Quên: ${m.content}`}>
                  <X size={14} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {canWrite && (
        <form className={s.add} onSubmit={add}>
          <input value={text} onChange={(e) => setText(e.target.value)} maxLength={300}
                 placeholder="Thêm điều AURELIA nên nhớ…" aria-label="Thêm ghi nhớ" />
          <Button size="sm" icon={Plus} type="submit" loading={adding} disabled={!text.trim()} aria-label="Thêm" />
        </form>
      )}
    </Card>
  );
}
