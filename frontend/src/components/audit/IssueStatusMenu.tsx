import { ChevronDown } from "lucide-react";
import { useTranslation } from "react-i18next";
import i18n from "@/i18n";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";

const statusLabelKeys: Record<string, string> = {
  open: "common:pending",
  new: "common:pending",
  confirmed: "agent:confirmedStatus",
  suspicious: "audit:suspicious",
  resolved: "common:resolved",
  false_positive: "common:falsePositive",
  fixed: "common:fixed",
  wont_fix: "projects:wontFix",
  verified: "common:verified",
  analyzing: "common:analyzing",
  needs_review: "agent:suspiciousNeedsReview",
  duplicate: "common:duplicate",
};

export function issueStatusLabel(status = "open") {
  const key = statusLabelKeys[status || "open"];
  return typeof key === "string" ? i18n.t(key) : status;
}

function statusBadgeClass(status?: string) {
  switch (status) {
    case "open":
      return "bg-sky-500/20 text-sky-700 dark:text-sky-400 border-sky-500/30";
    case "confirmed":
      return "bg-rose-500/20 text-rose-700 dark:text-rose-400 border-rose-500/30";
    case "resolved":
    case "fixed":
      return "bg-emerald-500/20 text-emerald-600 dark:text-emerald-400 border-emerald-500/30";
    case "false_positive":
    case "wont_fix":
    case "duplicate":
      return "bg-gray-500/20 text-gray-600 dark:text-gray-400 border-gray-500/30";
    default:
      return "bg-amber-500/20 text-amber-600 dark:text-amber-400 border-amber-500/30";
  }
}

export function IssueStatusMenu<T extends string>({ status, options, onChange }: {
  status?: string;
  options: readonly T[];
  onChange: (value: T) => void;
}) {
  const { t } = useTranslation();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm" className={`text-xs font-mono ${statusBadgeClass(status)}`}>
          {issueStatusLabel(status)}
          <ChevronDown className="w-3 h-3 ml-1" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {options.map(value => (
          <DropdownMenuItem key={value} onClick={() => onChange(value)}>
            {value === "open" || value === "new" ? t("common:restore") : issueStatusLabel(value)}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
