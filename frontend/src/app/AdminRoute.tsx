import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, Outlet } from "react-router-dom";
import { useAuth } from "@/shared/context/AuthContext";

export function AdminRoute({ children }: { children?: ReactNode }) {
  const { t } = useTranslation();
  const { isLoading, isAdmin } = useAuth();
  if (isLoading) {
    return <div role="status" className="flex h-screen items-center justify-center gap-3">
      <div className="loading-spinner motion-reduce:animate-none" />{t("common:uiLoading")}
    </div>;
  }
  if (!isAdmin) return <Navigate to="/settings" replace />;
  return children ?? <Outlet />;
}
