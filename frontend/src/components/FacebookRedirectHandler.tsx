import { useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { auth } from "../api/endpoints";
import { takeFacebookResult } from "../lib/social";
import { useAuth } from "../state/AuthContext";
import { useToast } from "../state/ToastContext";

/**
 * Xử lý token Facebook sau khi facebook.com chuyển người dùng quay về (main.tsx đã bắt token và đưa về trang cũ):
 * đăng nhập/đăng ký (mode "login") hoặc liên kết với tài khoản đang đăng nhập (mode "link"). Không render gì.
 */
export function FacebookRedirectHandler() {
  const { loginSocial } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;              // StrictMode chạy effect 2 lần khi dev: chỉ xử lý một lần
    started.current = true;
    const r = takeFacebookResult();
    if (!r) return;
    if (!r.token) {
      toast.error(r.error ?? "Đăng nhập Facebook không thành công.");
      return;
    }
    (async () => {
      try {
        if (r.mode === "link") {
          await auth.link("facebook", r.token!);
          toast.success("Đã liên kết Facebook. Lần sau có thể đăng nhập bằng Facebook.");
        } else {
          await loginSocial("facebook", r.token!, r.remember);
        }
        navigate(r.next, { replace: true });
      } catch (e) {
        toast.error((e as Error).message);
      }
    })();
  }, [loginSocial, navigate, toast]);

  return null;
}
