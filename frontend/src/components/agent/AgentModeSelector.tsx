import { Bot, Zap } from "lucide-react";
import { cn } from "@/shared/utils/utils";

export type AuditMode = "fast" | "agent";

interface AgentModeSelectorProps {
  value: AuditMode;
  onChange: (mode: AuditMode) => void;
  disabled?: boolean;
}

export default function AgentModeSelector({ value, onChange, disabled }: AgentModeSelectorProps) {
  return <fieldset disabled={disabled}>
    <legend className="mb-2 text-sm font-semibold">审计模式</legend>
    <div className="grid grid-cols-2 gap-2">
      {([
        { id: "fast", name: "快速审计", detail: "逐文件检查代码问题", icon: Zap },
        { id: "agent", name: "Agent 审计", detail: "跨文件审查与证据链", icon: Bot },
      ] as const).map(({ id, name, detail, icon: Icon }) => <label key={id} className={cn("cursor-pointer rounded-lg border border-border p-3 transition-colors focus-within:ring-2 focus-within:ring-primary", value === id && "border-primary/50 bg-primary/5")}>
        <input type="radio" name="auditMode" className="sr-only" checked={value === id} onChange={() => onChange(id)} />
        <span className="flex items-center gap-2 text-sm font-semibold"><Icon size={16} />{name}</span>
        <span className="mt-1 block text-xs text-muted-foreground">{detail}</span>
      </label>)}
    </div>
  </fieldset>;
}
