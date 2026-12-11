import { useEffect, useState, type FormEvent } from "react";
import { CircleAlert, KeyRound, Lock, Mail, Trash2 } from "lucide-react";
import { auth } from "../api/endpoints";
import { useAuth } from "../state/AuthContext";
import { useToast } from "../state/ToastContext";
import { Button, Input, Modal } from "./ui";

const errorBox = {
  display: "flex", gap: 8, alignItems: "flex-start", padding: "10px 12px", borderRadius: 12, fontSize: 13,
  color: "var(--c-danger)", background: "color-mix(in srgb, var(--c-danger) 10%, transparent)",
  border: "1px solid color-mix(in srgb, var(--c-danger) 30%, transparent)",
} as const;

/** Đổi mật khẩu; tài khoản chỉ dùng Google/Facebook (chưa có mật khẩu) thì "Đặt mật khẩu" không cần mật khẩu cũ. */
export function ChangePasswordModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { user, acceptToken } = useAuth();
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const hasPassword = user?.has_password ?? true;
  const mismatch = confirm.length > 0 && confirm !== next;

  useEffect(() => {
    if (open) { setCurrent(""); setNext(""); setConfirm(""); setError(null); }
  }, [open]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (next.length < 8 || next !== confirm || (hasPassword && !current)) return;
    setError(null);
    setBusy(true);
    try {
      const { access_token } = await auth.changePassword(hasPassword ? current : null, next);
      await acceptToken(access_token);              // token cũ đã hết hiệu lực
      toast.success(hasPassword ? "Đã đổi mật khẩu. Các thiết bị khác đã bị đăng xuất."
                                : "Đã đặt mật khẩu. Giờ bạn đăng nhập được bằng email và mật khẩu.");
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open={open} onClose={onClose} title={hasPassword ? "Đổi mật khẩu" : "Đặt mật khẩu"}>
      <form onSubmit={onSubmit} noValidate style={{ display: "grid", gap: 14 }}>
        {!hasPassword && (
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>
            Tài khoản của bạn đang chỉ đăng nhập bằng Google/Facebook. Đặt mật khẩu để đăng nhập được cả bằng email.
          </p>
        )}
        {error && <div style={errorBox} role="alert"><CircleAlert size={16} />{error}</div>}
        {hasPassword && (
          <Input label="Mật khẩu hiện tại" type="password" icon={Lock} autoComplete="current-password" autoFocus
                 value={current} onChange={(e) => setCurrent(e.target.value)} />
        )}
        <Input label="Mật khẩu mới" type="password" icon={KeyRound} placeholder="Tối thiểu 8 ký tự" autoComplete="new-password"
               autoFocus={!hasPassword} value={next} onChange={(e) => setNext(e.target.value)}
               error={next.length > 0 && next.length < 8 ? "Mật khẩu cần tối thiểu 8 ký tự" : null} />
        <Input label="Nhập lại mật khẩu mới" type="password" icon={KeyRound} autoComplete="new-password"
               value={confirm} onChange={(e) => setConfirm(e.target.value)}
               error={mismatch ? "Hai mật khẩu không khớp" : null} />
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
          <Button type="button" variant="ghost" onClick={onClose}>Huỷ</Button>
          <Button type="submit" variant="primary" icon={KeyRound} loading={busy}
                  disabled={next.length < 8 || next !== confirm || (hasPassword && !current)}>
            {hasPassword ? "Đổi mật khẩu" : "Đặt mật khẩu"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

/** Xoá vĩnh viễn tài khoản và toàn bộ dữ liệu. Xác nhận bằng mật khẩu (hoặc gõ lại email nếu chưa có mật khẩu). */
export function DeleteAccountModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { user, logout } = useAuth();
  const toast = useToast();
  const [secret, setSecret] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const hasPassword = user?.has_password ?? true;
  const ready = hasPassword ? secret.length > 0 : secret.trim().toLowerCase() === user?.email.toLowerCase();

  useEffect(() => {
    if (open) { setSecret(""); setError(null); }
  }, [open]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!ready) return;
    setError(null);
    setBusy(true);
    try {
      await auth.deleteAccount(hasPassword ? secret : null, hasPassword ? null : secret.trim());
      onClose();
      logout();
      toast.success("Đã xoá tài khoản và toàn bộ dữ liệu. Cảm ơn bạn đã dùng AURELIA.");
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <Modal open={open} onClose={onClose} title="Xoá tài khoản">
      <form onSubmit={onSubmit} noValidate style={{ display: "grid", gap: 14 }}>
        <div style={{ ...errorBox, color: "var(--c-text)", display: "block", lineHeight: 1.55 }}>
          <strong style={{ color: "var(--c-danger)" }}>Không thể hoàn tác.</strong> Sẽ xoá vĩnh viễn:
          <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
            <li>tài khoản và liên kết Google/Facebook;</li>
            <li>gia đình của bạn cùng mọi thành viên trong đó;</li>
            <li>hồ sơ sức khoẻ, lịch, lịch sử trò chuyện, ghi nhớ, ảnh đơn thuốc và ảnh đại diện;</li>
            <li>hồ sơ của bạn trong gia đình người khác (gia đình đó vẫn giữ nguyên).</li>
          </ul>
        </div>
        {error && <div style={errorBox} role="alert"><CircleAlert size={16} />{error}</div>}
        {hasPassword ? (
          <Input label="Nhập mật khẩu để xác nhận" type="password" icon={Lock} autoComplete="current-password" autoFocus
                 value={secret} onChange={(e) => setSecret(e.target.value)} />
        ) : (
          <Input label={<>Gõ lại email <strong>{user?.email}</strong> để xác nhận</>} type="email" icon={Mail}
                 autoComplete="off" autoFocus value={secret} onChange={(e) => setSecret(e.target.value)} />
        )}
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
          <Button type="button" variant="ghost" onClick={onClose}>Huỷ</Button>
          <Button type="submit" variant="danger" icon={Trash2} loading={busy} disabled={!ready}>
            Xoá vĩnh viễn
          </Button>
        </div>
      </form>
    </Modal>
  );
}
