import { Navigate, Route, Routes } from "react-router-dom";
import AppShell from "./components/layout/AppShell";
import { FacebookRedirectHandler } from "./components/FacebookRedirectHandler";
import AuthLayout from "./pages/auth/AuthLayout";
import LoginPage from "./pages/auth/LoginPage";
import RegisterPage from "./pages/auth/RegisterPage";
import { ForgotPasswordPage, ResetPasswordPage } from "./pages/auth/PasswordPages";
import { CalendarPage, ChatPage, DashboardPage, RecordsPage } from "./pages/lazy";
import { DataDeletionPage, PrivacyPage, TermsPage } from "./pages/legal/LegalPage";
import { useAuth } from "./state/AuthContext";

export default function App() {
  const { ready } = useAuth();
  if (!ready) return null;          // đang kiểm tra token cũ: không render gì để tránh nháy trang đăng nhập

  return (
    <>
    <FacebookRedirectHandler />
    <Routes>
      {/* Trang công khai, không cần đăng nhập (Meta/Google yêu cầu URL công khai khi bật đăng nhập mạng xã hội) */}
      <Route path="/privacy" element={<PrivacyPage />} />
      <Route path="/terms" element={<TermsPage />} />
      <Route path="/data-deletion" element={<DataDeletionPage />} />
      <Route element={<AuthLayout />}>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/forgot-password" element={<ForgotPasswordPage />} />
        <Route path="/reset-password" element={<ResetPasswordPage />} />
      </Route>
      <Route element={<AppShell />}>
        <Route index element={<DashboardPage />} />
        <Route path="/chat" element={<ChatPage />} />
        <Route path="/calendar" element={<CalendarPage />} />
        <Route path="/records" element={<RecordsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
    </>
  );
}
