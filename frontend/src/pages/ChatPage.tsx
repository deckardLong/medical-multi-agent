import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  ArrowRight, CircleAlert, FileImage, History, Hourglass, MessageSquarePlus, Paperclip, SendHorizontal,
  ShieldAlert, Sparkles, Undo2, X,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { Avatar, Badge, Button, Card, Empty, Skeleton } from "../components/ui";
import { Markdown } from "../components/Markdown";
import { AureliaMark } from "../components/AureliaMark";
import { calendar, chat, dashboard, documents, records } from "../api/endpoints";
import type { ChatMessage, ChatSessionInfo } from "../api/types";
import { useMembers } from "../state/MemberContext";
import { useToast } from "../state/ToastContext";
import { useAsync } from "../lib/useAsync";
import { MEMBER_TYPE, fmtDate, fmtTime } from "../lib/format";
import { ConversationList } from "../components/ConversationList";
import { MemoryCard } from "../components/MemoryCard";
import { AvatarUploader } from "../components/AvatarUploader";
import s from "./chat.module.css";

const MAX_FILE = 10 * 1024 * 1024;
const ACCEPT = ["image/jpeg", "image/png", "image/webp"];
const MAX_CHARS = 2000;                  // khớp PRODUCT_CHAT_MAX_CHARS của backend (chat/schemas.py)

interface Pending { file: File; url: string }

export default function ChatPage() {
  const { current, reload: reloadMembers } = useMembers();
  const toast = useToast();
  const navigate = useNavigate();
  const memberId = current?.id;

  const history = useAsync(() => (memberId ? chat.history(memberId) : Promise.resolve([])), [memberId]);
  const overview = useAsync(() => dashboard.get(), []);
  const sessions = useAsync(() => (memberId ? chat.sessions(memberId) : Promise.resolve([])), [memberId]);
  // Cuộc cũ đang xem lại (chỉ đọc); null = cuộc hiện tại
  const [viewing, setViewing] = useState<ChatSessionInfo | null>(null);
  useEffect(() => setViewing(null), [memberId]);
  const viewed = useAsync(() => (viewing && memberId ? chat.sessionMessages(memberId, viewing.id) : Promise.resolve(null)),
                          [memberId, viewing?.id]);
  const pending = useAsync(async () => {
    if (!memberId) return 0;
    const [r, e] = await Promise.all([records.list(memberId, "pending"), calendar.pending(memberId)]);
    return r.length + e.length;
  }, [memberId]);

  const [text, setText] = useState("");
  const [files, setFiles] = useState<Pending[]>([]);
  const [sending, setSending] = useState(false);
  const [starting, setStarting] = useState(false);
  const [memTick, setMemTick] = useState(0);        // tăng sau mỗi câu trả lời → khung ghi nhớ tải lại (trích nền)
  const [elapsed, setElapsed] = useState(0);
  const [queuePos, setQueuePos] = useState<number | null>(null);   // đang xếp hàng sau câu hỏi của người khác
  const threadRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const activeMember = useRef(memberId);
  activeMember.current = memberId;

  const messages = history.data ?? [];
  const shown = viewing ? viewed.data ?? [] : messages;          // tin nhắn đang hiển thị trong khung chat
  const card = overview.data?.members.find((m) => m.id === memberId);

  // Cuộn xuống cuối khi có tin mới — layout effect để không thấy khung hình "nhảy"
  useLayoutEffect(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [shown.length, sending, viewing?.id]);

  useEffect(() => {
    if (!sending) return;
    setElapsed(0);
    const t = setInterval(() => setElapsed((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [sending]);

  const filesRef = useRef(files);
  filesRef.current = files;
  useEffect(() => () => filesRef.current.forEach((f) => URL.revokeObjectURL(f.url)), []);   // dọn object URL khi rời trang

  function autosize() {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }

  function pickFiles(e: ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(e.target.files ?? []);
    e.target.value = "";
    const ok: Pending[] = [];
    for (const f of picked) {
      if (!ACCEPT.includes(f.type)) toast.error(`${f.name}: chỉ nhận ảnh JPEG, PNG hoặc WEBP`);
      else if (f.size > MAX_FILE) toast.error(`${f.name}: ảnh vượt quá 10MB`);
      else ok.push({ file: f, url: URL.createObjectURL(f) });
    }
    setFiles((xs) => [...xs, ...ok].slice(0, 3));
  }

  function removeFile(url: string) {
    URL.revokeObjectURL(url);
    setFiles((xs) => xs.filter((f) => f.url !== url));
  }

  async function startNewChat() {
    if (!memberId || sending || starting) return;
    setStarting(true);
    try {
      await chat.newSession(memberId);
      files.forEach((f) => URL.revokeObjectURL(f.url));
      setText("");
      setFiles([]);
      setViewing(null);
      await Promise.all([history.reload(), sessions.reload()]);   // cuộc mới → lịch sử trống
      toast.success("Đã bắt đầu cuộc trò chuyện mới");
      inputRef.current?.focus();
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setStarting(false);
    }
  }

  async function send() {
    const content = text.trim() || (files.length ? "Đọc giúp tôi đơn thuốc này" : "");
    if (!memberId || !content || sending) return;
    const forMember = memberId;
    const sentFiles = files;
    const optimistic: ChatMessage = { id: `tmp-${Date.now()}`, role: "user", content,
                                      attachments: sentFiles.length ? sentFiles.map((f) => f.url) : null };
    history.setData([...messages, optimistic]);
    setText("");
    setFiles([]);
    requestAnimationFrame(autosize);
    setSending(true);
    try {
      const ids = await Promise.all(sentFiles.map((f) => documents.upload(forMember, f.file).then((d) => d.id)));
      await chat.ask(forMember, content, ids, { onQueue: setQueuePos });   // chạy nền + hỏi kết quả (xem endpoints.ts)
      if (activeMember.current !== forMember) return;      // đã đổi sang thành viên khác trong lúc chờ
      await Promise.all([history.reload(), sessions.reload()]);   // id thật + câu trả lời đã lưu; tiêu đề/số tin trong danh sách
      setMemTick((x) => x + 1);
      if (ids.length) pending.reload();
    } catch (err) {
      toast.error((err as Error).message);
      if (activeMember.current === forMember) {
        history.setData((xs) => (xs ?? []).filter((m) => m.id !== optimistic.id));
        setText(content);
        setFiles(sentFiles);
        return;
      }
    } finally {
      setSending(false);
      setQueuePos(null);
    }
    sentFiles.forEach((f) => URL.revokeObjectURL(f.url));
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {   // isComposing: đang gõ dấu tiếng Việt (IME)
      e.preventDefault();
      send();
    }
  }

  function openSession(it: ChatSessionInfo) {
    setViewing(it.is_current ? null : it);
  }

  async function deleteSession(it: ChatSessionInfo) {
    if (!memberId) return;
    try {
      await chat.deleteSession(memberId, it.id);
      if (viewing?.id === it.id) setViewing(null);
      await Promise.all([sessions.reload(), it.is_current ? history.reload() : Promise.resolve()]);
      toast.success("Đã xoá cuộc trò chuyện");
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  const questions = useMemo(() => messages.filter((m) => m.role === "user" && !m.id.startsWith("tmp-")).reverse(), [messages]);
  const docsSent = messages.filter((m) => m.attachments?.length).length;

  if (!current) return <Skeleton h={400} />;

  return (
    <div className={s.layout}>
      {/* ---------- Cột trái ---------- */}
      <div className={s.col}>
        <Card>
          <div className={s.eyebrow}><span>Trợ lý của bạn</span><Badge tone="info">Qwen 2.5</Badge></div>
          <h2 className={`${s.doctor} gradient-text`}>AURELIA</h2>
          <p className={s.fullName}>Assisted Understanding &amp; Reasoning for Evidence-based Life &amp; Integrated Assistance</p>
          <p className={s.disclaimer}>
            AURELIA không thay thế bác sĩ. Hãy hỏi ý kiến chuyên gia y tế trước khi dùng thuốc; tự điều trị có thể
            gây hại cho sức khoẻ.
          </p>
          {/* Gửi ảnh đơn thuốc vẫn ở nút đính kèm cạnh ô nhập tin nhắn */}
          <Button variant="primary" block icon={MessageSquarePlus} loading={starting}
                  disabled={sending || !messages.length} onClick={startNewChat}
                  title={sending ? "Chờ AURELIA trả lời xong" : !messages.length ? "Cuộc trò chuyện hiện tại còn trống" : undefined}>
            Cuộc trò chuyện mới
          </Button>
        </Card>
        <Card className={s.col} title="Cuộc trò chuyện">
          <div className={s.history}>
            <ConversationList items={sessions.data} loading={sessions.loading} selected={viewing?.id ?? null}
                              onOpen={openSession} onDelete={deleteSession} disabled={sending} />
          </div>
        </Card>
      </div>

      {/* ---------- Cột giữa ---------- */}
      <div className={s.col}>
        <div className={s.chatHead}>
          <h2>Trò chuyện với AURELIA</h2>
          <Badge tone="success">
            Đang hỏi cho: {current.member_type === "self" ? `Bản thân (${current.display_name})` : current.display_name}
          </Badge>
        </div>

        {viewing && (
          <div className={s.viewing}>
            <History size={16} aria-hidden />
            <span>Đang xem lại cuộc trò chuyện ngày {fmtDate(viewing.created_at)} lúc {fmtTime(viewing.created_at)} (chỉ đọc)</span>
            <Button size="sm" icon={Undo2} onClick={() => setViewing(null)}>Về cuộc hiện tại</Button>
          </div>
        )}
        <div className={s.thread} ref={threadRef} aria-live="polite">
          {(viewing ? viewed.error : history.error) &&
            <Empty icon={CircleAlert} title="Không tải được lịch sử">{viewing ? viewed.error : history.error}</Empty>}
          {(viewing ? viewed.loading && !viewed.data : history.loading && !history.data) && <><Skeleton h={60} w="70%" /><Skeleton h={90} w="80%" style={{ alignSelf: "flex-end" }} /></>}
          {!viewing && history.data && !messages.length && !sending && (
            <Empty icon={Sparkles} title={`Bắt đầu hỏi về sức khoẻ của ${current.display_name}`}>
              Ví dụ: "Bé bị sốt 38.5 độ nên làm gì?", hoặc gửi ảnh đơn thuốc để AURELIA đọc và tạo đề xuất hồ sơ.
            </Empty>
          )}
          <AnimatePresence initial={false}>
            {shown.map((m) => (
              <motion.div key={m.id} id={`msg-${m.id}`} className={`${s.msg} ${m.role === "user" ? s.msgUser : ""}`}
                          initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
                          transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}>
                {m.role === "user" ? <Avatar name={current.display_name} size={34} memberId={current.id} version={current.avatar_updated_at} />
                  : <span className={s.badgeOk} title="AURELIA"><AureliaMark size={24} mono /></span>}
                <div className={`${s.bubble} ${m.role === "user" ? s.bubbleUser : ""}`}>
                  {m.role === "assistant" ? <Markdown text={m.content} /> : m.content}
                  {!!m.attachments?.length && (
                    <div className={s.attach}><Paperclip size={13} />{m.attachments.length} ảnh đính kèm</div>
                  )}
                </div>
              </motion.div>
            ))}
          </AnimatePresence>
          {sending && !viewing && (
            <motion.div className={s.typing} initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
              <span className={s.badgeOk}><AureliaMark size={24} mono /></span>
              <span className={s.dots}><i /><i /><i /></span>
              {queuePos ? <>Đang xếp hàng · {queuePos === 1 ? "bạn là người tiếp theo" : `còn ${queuePos - 1} người trước bạn`} · {elapsed}s</>
                        : <>AURELIA đang soạn trả lời · {elapsed}s</>}
              {!queuePos && elapsed > 20 && <span>(chạy trên CPU, đọc ảnh đơn thuốc có thể mất 3–5 phút)</span>}
            </motion.div>
          )}
        </div>

        <div className={s.composer}>
          <input ref={fileRef} type="file" accept={ACCEPT.join(",")} multiple hidden onChange={pickFiles} />
          <Button icon={FileImage} onClick={() => fileRef.current?.click()} aria-label="Đính kèm ảnh đơn thuốc"
                  disabled={sending || files.length >= 3 || !!viewing} />
          <div className={s.inputBox}>
            {!!files.length && (
              <div className={s.files}>
                {files.map((f) => (
                  <div key={f.url} className={s.file}>
                    <img src={f.url} alt={f.file.name} />
                    <button onClick={() => removeFile(f.url)} aria-label={`Bỏ ${f.file.name}`}><X size={12} /></button>
                  </div>
                ))}
              </div>
            )}
            <textarea ref={inputRef} rows={1} value={text} maxLength={MAX_CHARS}
                      placeholder={viewing ? "Đang xem cuộc trò chuyện cũ — bấm \"Về cuộc hiện tại\" để hỏi tiếp"
                                           : "Nhập câu hỏi... (Enter để gửi, Shift+Enter xuống dòng)"}
                      onChange={(e) => { setText(e.target.value); autosize(); }} onKeyDown={onKey} disabled={sending || !!viewing} />
            {text.length > MAX_CHARS * 0.8 && (
              <div className="muted" style={{ fontSize: 11, textAlign: "right", paddingRight: 4,
                                              color: text.length >= MAX_CHARS ? "var(--c-danger)" : undefined }}>
                {text.length}/{MAX_CHARS} ký tự
              </div>
            )}
          </div>
          <Button variant="primary" icon={SendHorizontal} onClick={send} loading={sending}
                  disabled={(!text.trim() && !files.length) || !!viewing}>Gửi</Button>
        </div>
      </div>

      {/* ---------- Cột phải ---------- */}
      <div className={s.col}>
        <Card>
          <div className={s.eyebrow}><span>Hồ sơ đang xem</span></div>
          <div style={{ marginTop: 14 }}>
            {card?.health_visible === false
              ? <Avatar name={current.display_name} size={64} memberId={current.id} version={current.avatar_updated_at} />
              : <AvatarUploader memberId={current.id} name={current.display_name} version={current.avatar_updated_at}
                                onChanged={() => Promise.all([reloadMembers(), overview.reload()])} />}
          </div>
          <h3 className={s.profileName}>{current.display_name}</h3>
          <div className={s.meta}>
            <span>{MEMBER_TYPE[current.member_type]}</span>
            {card?.age != null && <><span>•</span><span>{card.age} tuổi</span></>}
          </div>
          {card?.health_visible === false ? (
            <p className="muted" style={{ fontSize: 13 }}>Người này tự quản lý hồ sơ sức khoẻ.</p>
          ) : (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 12 }}>
              {card?.allergies?.map((a) => <Badge key={a} tone="danger" icon={ShieldAlert}>Dị ứng: {a}</Badge>)}
              {card?.conditions?.map((c) => <Badge key={c} tone="warning">{c}</Badge>)}
              {card && !card.allergies?.length && !card.conditions?.length &&
                <span className="muted" style={{ fontSize: 13 }}>Chưa ghi nhận dị ứng hay bệnh nền.</span>}
            </div>
          )}
          <div className={s.kv}><span>Câu hỏi trong cuộc này</span><span>{questions.length}</span></div>
          <div className={s.kv}><span>Ảnh gửi trong cuộc này</span><span>{docsSent}</span></div>
          <div className={s.kv}><span>Mục hồ sơ đã xác nhận</span><span>{card?.confirmed_records ?? "—"}</span></div>
        </Card>
        {/* thành viên tự quản lý hồ sơ: chủ gia đình không xem được ghi nhớ của họ (backend trả 404) → ẩn */}
        {card?.health_visible !== false &&
          <MemoryCard key={current.id} memberId={current.id} canWrite refreshKey={memTick} />}
        <Card tone="accent">
          <div className={s.eyebrow} style={{ color: "inherit", opacity: 0.8 }}><span>Cần bạn xem lại</span><Hourglass size={14} /></div>
          <h3 style={{ fontSize: 22, margin: "6px 0 4px" }}>
            <span style={{ fontFamily: "var(--font-body)", fontVariantNumeric: "tabular-nums" }}>{pending.data ?? 0}</span> đề xuất
          </h3>
          <p style={{ fontSize: 13, opacity: 0.85, marginBottom: 14 }}>
            AURELIA chỉ tạo đề xuất. Hồ sơ và lịch chỉ có hiệu lực khi bạn xác nhận.
          </p>
          <Button block icon={ArrowRight} onClick={() => navigate("/records")}>Xem đề xuất</Button>
        </Card>
      </div>
    </div>
  );
}
