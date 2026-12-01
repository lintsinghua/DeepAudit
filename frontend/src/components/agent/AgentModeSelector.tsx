import { useTranslation } from "react-i18next";
import { Bot, FileCode2 } from "lucide-react";
import { cn } from "@/shared/utils/utils";

export type AuditMode = "fast" | "agent";

interface AgentModeSelectorProps {
  value: AuditMode;
  onChange: (mode: AuditMode) => void;
  disabled?: boolean;
}

export default function AgentModeSelector({ value, onChange, disabled }: AgentModeSelectorProps) {
  const { t: translate } = useTranslation();
  return (
    <fieldset disabled={disabled} className="space-y-2">
      <legend className="mb-2 text-xs font-mono font-bold uppercase text-muted-foreground">
        {translate("agent:auditMode")}
      </legend>
      <div className="grid grid-cols-2 gap-2.5">
        {([
          { id: "agent", name: translate("common:agentAuditMode"), detail: translate("agent:crossFileReviewAndEvidenceChains"), icon: Bot },
          { id: "fast", name: translate("agent:quickAudit"), detail: translate("agent:checkCodeOneFileAtATime"), icon: FileCode2 },
        ] as const).map(({ id, name, detail, icon: Icon }) => (
          <label
            key={id}
            className={cn(
              "cursor-pointer rounded-lg border border-border p-3 transition-colors hover:border-primary/40 focus-within:ring-2 focus-within:ring-primary",
              value === id && "border-primary/60 bg-primary/10"
            )}
          >
            <input type="radio" name="auditMode" className="sr-only" checked={value === id} onChange={() => onChange(id)} />
            <span className="flex items-center gap-2 font-mono text-sm font-semibold text-foreground">
              <Icon size={16} className={value === id ? "text-primary" : "text-muted-foreground"} />
              {name}
            </span>
            <span className="mt-1 block font-mono text-xs text-muted-foreground">{detail}</span>
          </label>
        ))}
      </div>
      {value === "fast" && (
        <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 font-mono text-xs leading-relaxed text-amber-700 dark:text-amber-300">
          {translate("agent:fileByFileModeNotice")}
        </p>
      )}
    </fieldset>
  );
}
