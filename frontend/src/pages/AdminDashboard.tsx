import { Users } from "lucide-react";
import { useTranslation } from "react-i18next";
import { UserManagement } from "@/components/admin/UserManagement";

export default function AdminDashboard() {
  const { t } = useTranslation();
  return (
    <div className="space-y-6 p-6 cyber-bg-elevated min-h-screen font-mono relative">
      <div className="absolute inset-0 cyber-grid-subtle pointer-events-none" />
      <div className="relative z-10 space-y-6">
        <div className="cyber-card p-0">
          <div className="cyber-card-header max-md:pl-14">
            <Users className="size-5 text-primary" />
            <h1 className="text-lg font-bold uppercase tracking-wider">{t("common:userManagement")}</h1>
          </div>
        </div>
        <UserManagement />
      </div>
    </div>
  );
}
