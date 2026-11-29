import { useEffect, useState } from "react";
import { MessageSquareText, Trash2 } from "lucide-react";
import type { ChatSessionInfo, UUID } from "../api/types";
import { relative } from "../lib/format";
import { Empty, Skeleton } from "./ui";
import s from "./ConversationList.module.css";

/**
 * Danh sách cuộc trò chuyện của thành viên (mới nhất trước). Bấm để xem lại; cuộc cũ chỉ xem (AURELIA luôn trả lời
 * trong cuộc hiện tại). Xoá 2 bước: bấm thùng rác → "Xoá?" trong 3 giây → bấm lần nữa mới xoá.
 */
export function ConversationList({ items, loading, selected, onOpen, onDelete, disabled }: {
  items: ChatSessionInfo[] | null;
  loading: boolean;
  selected: UUID | null;                 // null = đang ở cuộc hiện tại
  onOpen: (item: ChatSessionInfo) => void;
  onDelete: (item: ChatSessionInfo) => Promise<void>;
  disabled?: boolean;                    // đang chờ AURELIA trả lời: không xoá được
}) {
  const [armed, setArmed] = useState<UUID | null>(null);
  const [deleting, setDeleting] = useState<UUID | null>(null);

  useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(null), 3000);
    return () => clearTimeout(t);
  }, [armed]);

  if (loading && !items) return <Skeleton h={120} />;
  if (!items?.length) return <Empty icon={MessageSquareText} title="Chưa có cuộc trò chuyện" />;

  return (
    <ul className={s.list}>
      {items.map((it) => {
        const active = it.is_current ? selected === null : selected === it.id;
        const canDelete = it.message_count > 0 && !disabled;
        return (
          <li key={it.id} className={`${s.item} ${active ? s.active : ""}`}>
            <button type="button" className={s.open} onClick={() => onOpen(it)} title={it.title ?? undefined}
                    aria-current={active ? "true" : undefined}>
              <span className={s.title}>
                {it.title ?? <em className={s.untitled}>Cuộc trò chuyện mới</em>}
              </span>
              <span className={s.meta}>
                {it.is_current && <span className={s.now}>Hiện tại</span>}
                {it.message_count > 0 ? `${relative(it.last_message_at)} · ${it.message_count} tin nhắn` : "Chưa có tin nhắn"}
              </span>
            </button>
            {canDelete && (
              <button type="button" className={`${s.del} ${armed === it.id ? s.armed : ""}`}
                      disabled={deleting === it.id}
                      aria-label={armed === it.id ? "Bấm lần nữa để xoá" : `Xoá cuộc trò chuyện ${it.title ?? ""}`}
                      onClick={async () => {
                        if (armed !== it.id) { setArmed(it.id); return; }
                        setArmed(null);
                        setDeleting(it.id);
                        try { await onDelete(it); } finally { setDeleting(null); }
                      }}>
                {armed === it.id ? "Xoá?" : <Trash2 size={14} />}
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
