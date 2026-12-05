/**
 * Đăng nhập Google / Facebook phía trình duyệt: lấy token từ nhà cung cấp rồi gửi cho backend
 * (POST /auth/social/{provider}); backend tự xác minh token, frontend không tin bất kỳ thông tin nào trong token.
 * - Google: Google Identity Services → ID token (JWT). Nút do Google vẽ (bắt buộc theo quy định thương hiệu).
 * - Facebook: chuyển sang trang đăng nhập facebook.com rồi quay về → user access token (xem phần Facebook bên dưới).
 * Script Google chỉ nạp khi trang có nút đăng nhập; thiếu biến môi trường thì nút bị ẩn, không làm hỏng trang.
 */
export const GOOGLE_CLIENT_ID = (import.meta.env.VITE_GOOGLE_CLIENT_ID as string | undefined)?.trim() || "";
export const FACEBOOK_APP_ID = (import.meta.env.VITE_FACEBOOK_APP_ID as string | undefined)?.trim() || "";
// Phiên bản Graph API mới nhất lúc viết (07/2026). Meta ngừng hỗ trợ mỗi phiên bản sau ~2 năm → nâng định kỳ.
const FACEBOOK_SDK_VERSION = (import.meta.env.VITE_FACEBOOK_SDK_VERSION as string | undefined)?.trim() || "v26.0";

const scripts = new Map<string, Promise<void>>();

function loadScript(src: string): Promise<void> {
  let p = scripts.get(src);
  if (!p) {
    p = new Promise<void>((resolve, reject) => {
      const el = document.createElement("script");
      el.src = src;
      el.async = true;
      el.defer = true;
      el.onload = () => resolve();
      el.onerror = () => {
        scripts.delete(src);                         // lỗi mạng / bị trình chặn quảng cáo chặn → lần sau thử lại
        el.remove();
        reject(new Error("Không tải được dịch vụ đăng nhập. Kiểm tra mạng hoặc tắt trình chặn quảng cáo rồi thử lại."));
      };
      document.head.appendChild(el);
    });
    scripts.set(src, p);
  }
  return p;
}

/* ---------------- Google ---------------- */
interface GoogleId {
  initialize(cfg: { client_id: string; callback: (r: { credential?: string }) => void; ux_mode?: "popup";
                    auto_select?: boolean; cancel_on_tap_outside?: boolean; use_fedcm_for_button?: boolean }): void;
  renderButton(el: HTMLElement, opts: Record<string, unknown>): void;
}
type GoogleWindow = Window & { google?: { accounts: { id: GoogleId } } };

let googleCallback: (idToken: string) => void = () => undefined;
let googleReady: Promise<GoogleId> | null = null;

function google(): Promise<GoogleId> {
  if (!googleReady) {
    googleReady = loadScript("https://accounts.google.com/gsi/client").then(() => {
      const id = (window as GoogleWindow).google!.accounts.id;
      // initialize chỉ gọi MỘT lần cho cả trang (gọi lại nhiều lần Google sẽ cảnh báo); callback được thay theo nút đang hiện
      id.initialize({ client_id: GOOGLE_CLIENT_ID, ux_mode: "popup", auto_select: false, use_fedcm_for_button: true,
                      callback: (r) => { if (r.credential) googleCallback(r.credential); } });
      return id;
    }).catch((e) => { googleReady = null; throw e; });
  }
  return googleReady;
}

export async function renderGoogleButton(el: HTMLElement, onIdToken: (idToken: string) => void,
                                         opts: { dark: boolean; text: "signin_with" | "signup_with" | "continue_with"; width: number }) {
  const id = await google();
  googleCallback = onIdToken;
  el.innerHTML = "";
  id.renderButton(el, {
    type: "standard", size: "large", shape: "rectangular", logo_alignment: "left", locale: "vi",
    theme: opts.dark ? "filled_black" : "outline", text: opts.text, width: Math.round(Math.min(400, opts.width)),
  });
}

/* ---------------- Facebook ----------------
 * Chuyển hẳn sang trang đăng nhập của facebook.com rồi quay về (OAuth implicit, response_type=token), KHÔNG dùng JS SDK:
 * FB.login trên Chrome đi qua FedCM/popup và khi Facebook từ chối (thiếu quyền, sai domain, chặn popup) SDK im lặng,
 * không gọi callback → nút xoay mãi. Chuyển trang thì lỗi cấu hình hiện thẳng trên trang Facebook, và chạy tốt trên điện thoại.
 * redirect_uri là trang gốc "/" (trùng Site URL của app Facebook); main.tsx bắt token trong URL trước khi router chạy.
 */
export type FacebookMode = "login" | "link";
interface FacebookPending { state: string; mode: FacebookMode; remember: boolean; returnTo: string; next: string }
export interface FacebookResult { mode: FacebookMode; remember: boolean; returnTo: string; next: string;
                                  token?: string; error?: string }
const FB_PENDING = "aurelia.fb.pending";
const FB_RESULT = "aurelia.fb.result";

/** Bắt đầu đăng nhập/liên kết Facebook: rời trang hiện tại. returnTo: trang quay về (hiện lỗi nếu có); next: trang sau khi thành công. */
export function startFacebookRedirect(mode: FacebookMode, opts: { remember?: boolean; next?: string } = {}) {
  const pending: FacebookPending = {
    state: crypto.getRandomValues(new Uint32Array(4)).join("-"),      // chống CSRF: token chỉ nhận khi state khớp
    mode, remember: opts.remember ?? true,
    returnTo: location.pathname + location.search, next: opts.next ?? location.pathname,
  };
  sessionStorage.setItem(FB_PENDING, JSON.stringify(pending));
  const q = new URLSearchParams({
    client_id: FACEBOOK_APP_ID, redirect_uri: `${location.origin}/`, response_type: "token", state: pending.state,
    scope: "public_profile,email", auth_type: "rerequest",           // rerequest: hỏi lại quyền email nếu lần trước bị bỏ chọn
  });
  location.assign(`https://www.facebook.com/${FACEBOOK_SDK_VERSION}/dialog/oauth?${q}`);
}

/** Gọi MỘT lần trong main.tsx trước khi render: Facebook quay về "/#access_token=…&state=…" (hoặc "?error=…").
 *  Lưu kết quả vào sessionStorage, xoá token khỏi URL (không để lại trong lịch sử trình duyệt) và trả về trang cũ. */
export function captureFacebookRedirect() {
  const hash = new URLSearchParams(location.hash.slice(1));
  const query = new URLSearchParams(location.search);
  const state = hash.get("state") ?? query.get("state");
  const raw = sessionStorage.getItem(FB_PENDING);
  if (!state || !raw) return;
  const pending = JSON.parse(raw) as FacebookPending;
  if (pending.state !== state) return;
  sessionStorage.removeItem(FB_PENDING);
  const token = hash.get("access_token") ?? undefined;
  const result: FacebookResult = {
    mode: pending.mode, remember: pending.remember, returnTo: pending.returnTo, next: pending.next, token,
    error: token ? undefined : query.get("error") === "access_denied" || hash.get("error") === "access_denied"
      ? "Bạn đã huỷ đăng nhập Facebook."
      : `Facebook từ chối đăng nhập: ${query.get("error_description") ?? hash.get("error_description") ?? "không rõ lý do"}`,
  };
  sessionStorage.setItem(FB_RESULT, JSON.stringify(result));
  history.replaceState(null, "", pending.returnTo);
}

/** Lấy (và xoá) kết quả Facebook đang chờ xử lý, nếu có. */
export function takeFacebookResult(): FacebookResult | null {
  const raw = sessionStorage.getItem(FB_RESULT);
  if (!raw) return null;
  sessionStorage.removeItem(FB_RESULT);
  return JSON.parse(raw) as FacebookResult;
}
