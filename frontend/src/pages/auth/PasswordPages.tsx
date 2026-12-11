import { useState, type FormEvent } from "react";
import { CircleAlert, KeyRound, Lock, Mail, MailCheck, Send } from "lucide-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Button, Input } from "../../components/ui";
import { auth } from "../../api/endpoints";
import { useAuth } from "../../state/AuthContext";
import { useToast } from "../../state/ToastContext";
import s from "./auth.module.css";

/** Quên mật khẩu: nhập email → backend gửi link (luôn trả cùng một câu, không lộ email nào có tài khoản). */
export function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      setSent((await auth.forgotPassword(email.trim())).detail);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1 className={s.title}>Quên mật khẩu</h1>
      <p className={s.subtitle}>Nhập email tài khoản, AURELIA sẽ gửi link để bạn đặt mật khẩu mới.</p>
      {sent ? (
        <div className={s.form}>
          <div className={s.notice} role="status"><MailCheck size={18} /><span>{sent}</span></div>
          <Button variant="secondary" icon={Send} block onClick={() => setSent(null)}>Gửi lại</Button>
        </div>
      ) : (
        <form className={s.form} onSubmit={onSubmit} noValidate>
          {error && <div className={s.formError} role="alert"><CircleAlert size={16} />{error}</div>}
          <Input label="Email" type="email" icon={Mail} placeholder="ban@email.com" autoComplete="email" autoFocus
                 value={email} onChange={(e) => setEmail(e.target.value)} required />
          <Button type="submit" variant="primary" icon={Send} loading={busy} block disabled={!email.includes("@")}>
            Gửi link đặt lại mật khẩu
          </Button>
        </form>
      )}
      <p className={s.switch}>Nhớ ra rồi?<Link to="/login">Đăng nhập</Link></p>
    </>
  );
}

/** Mở từ link trong email: /reset-password?token=… → đặt mật khẩu mới rồi đăng nhập luôn. */
export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { acceptToken } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mismatch = confirm.length > 0 && confirm !== password;

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (password.length < 8 || mismatch) return;
    setError(null);
    setBusy(true);
    try {
      const { access_token } = await auth.resetPassword(token, password);
      await acceptToken(access_token, false);
      toast.success("Đã đặt mật khẩu mới. Các thiết bị khác đã bị đăng xuất.");
      navigate("/", { replace: true });
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  if (!token) {
    return (
      <>
        <h1 className={s.title}>Link không hợp lệ</h1>
        <p className={s.subtitle}>Link đặt lại mật khẩu bị thiếu mã. Hãy mở đúng link trong email, hoặc yêu cầu link mới.</p>
        <p className={s.switch}><Link to="/forgot-password">Yêu cầu link mới</Link></p>
      </>
    );
  }

  return (
    <>
      <h1 className={s.title}>Đặt mật khẩu mới</h1>
      <p className={s.subtitle}>Sau khi đặt, mọi thiết bị đang đăng nhập tài khoản này sẽ bị đăng xuất.</p>
      <form className={s.form} onSubmit={onSubmit} noValidate>
        {error && (
          <div className={s.formError} role="alert">
            <CircleAlert size={16} />
            <span>{error} {error.includes("Link") && <Link to="/forgot-password">Yêu cầu link mới</Link>}</span>
          </div>
        )}
        <Input label="Mật khẩu mới" type="password" icon={Lock} placeholder="Tối thiểu 8 ký tự" autoComplete="new-password"
               autoFocus value={password} onChange={(e) => setPassword(e.target.value)}
               error={password.length > 0 && password.length < 8 ? "Mật khẩu cần tối thiểu 8 ký tự" : null} />
        <Input label="Nhập lại mật khẩu mới" type="password" icon={KeyRound} autoComplete="new-password"
               value={confirm} onChange={(e) => setConfirm(e.target.value)}
               error={mismatch ? "Hai mật khẩu không khớp" : null} />
        <Button type="submit" variant="primary" icon={KeyRound} loading={busy} block
                disabled={password.length < 8 || confirm !== password}>
          Đặt mật khẩu mới
        </Button>
      </form>
      <p className={s.switch}><Link to="/login">Về trang đăng nhập</Link></p>
    </>
  );
}
