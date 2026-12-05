import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { MotionConfig } from "framer-motion";
import App from "./App";
import { ThemeProvider } from "./theme/ThemeProvider";
import { AuthProvider } from "./state/AuthContext";
import { ToastProvider } from "./state/ToastContext";
import { captureFacebookRedirect } from "./lib/social";
import "./styles/global.css";

// Facebook vừa chuyển về "/#access_token=…": lấy token và trả URL về trang cũ TRƯỚC khi router đọc URL
captureFacebookRedirect();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {/* reducedMotion="user": tôn trọng cài đặt "giảm chuyển động" của hệ điều hành */}
    <MotionConfig reducedMotion="user">
      <ThemeProvider>
        <ToastProvider>
          <BrowserRouter>
            <AuthProvider>
              <App />
            </AuthProvider>
          </BrowserRouter>
        </ToastProvider>
      </ThemeProvider>
    </MotionConfig>
  </StrictMode>,
);
