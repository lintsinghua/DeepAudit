import { ArrowLeft, Download, Plus, ShieldCheck, Square } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Tag } from "./WorkbenchUI";
import { isV2Task, statusLabels } from "../workbench";
import type { HeaderProps } from "../types";

export function Header({ task, isRunning, isCancelling, onCancel, onExport, onNewAudit }: HeaderProps) {
  if (!task) return null;
  const v2 = isV2Task(task);
  return <header className="flex flex-wrap items-end justify-between gap-4">
    <div className="min-w-0 space-y-2">
      <Link to="/audit-tasks" className="inline-flex items-center gap-1 rounded text-xs text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-3.5" />审计任务
      </Link>
      <h1 className="flex items-center gap-2.5 text-xl font-semibold tracking-tight sm:text-2xl">
        <ShieldCheck className="size-6 shrink-0 text-primary" /><span className="break-all">{task.name || "白盒安全审计"}</span>
      </h1>
      <div className="flex flex-wrap items-center gap-2">
        <Tag className={isRunning ? "bg-primary/10 text-primary" : ""}>{statusLabels[task.status] ?? task.status}</Tag>
        {v2 ? <span className="text-xs text-muted-foreground">{({ standard: "标准引擎", deep_joern: "Joern", deep_codeql: "CodeQL" })[task.engine_mode]} / {({ quick: "快速", standard: "平衡", deep: "深度" })[task.audit_profile]}档</span>
          : <Tag>历史 v1 记录 (只读)</Tag>}
        {task.current_step && <span className="text-xs text-muted-foreground">{task.current_step}</span>}
      </div>
    </div>
    <div className="flex flex-wrap gap-2">
      {v2 && isRunning && <Button size="sm" variant="ghost" disabled={isCancelling} onClick={onCancel}><Square />停止任务</Button>}
      <Button size="sm" variant="outline" onClick={onExport}><Download />导出报告</Button>
      <Button size="sm" onClick={onNewAudit}><Plus />新建审计</Button>
    </div>
  </header>;
}
