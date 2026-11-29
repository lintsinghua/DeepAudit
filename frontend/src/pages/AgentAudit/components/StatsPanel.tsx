import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Check, Clock3, Coins, Layers3, ListChecks, ShieldCheck } from "lucide-react";
import type { AgentFinding, AgentTask } from "@/shared/api/agentTasks";
import { cn } from "@/shared/utils/utils";
import { elapsedTime, findingGroup, isV2Task, percent, phases } from "../workbench";
import { isTaskRunning } from "../utils";

function Metric({ label, icon, children, foot, value }: {
  label: string; icon: ReactNode; children: ReactNode; foot?: ReactNode; value?: number | null;
}) {
  return <div className="min-w-0 rounded-lg border border-border bg-card px-4 py-3.5">
    <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">{icon}{label}</div>
    <div className="mt-2 flex flex-wrap items-baseline justify-between gap-x-2 break-words text-xl font-semibold tabular-nums tracking-tight">
      <span>{children}</span>{value !== undefined && <span className="text-xs font-medium text-muted-foreground">{value === null ? "—" : `${value}%`}</span>}
    </div>
    {foot && <div className="mt-1 text-xs text-muted-foreground">{foot}</div>}
    {value !== undefined && <div role="meter" aria-label={label} aria-valuenow={value ?? undefined} aria-valuetext={value === null ? "暂无分母" : `${value}%`} aria-valuemin={0} aria-valuemax={100} className="mt-2 h-1 overflow-hidden rounded-full bg-muted">
      <div className="h-full rounded-full bg-primary motion-safe:transition-[width]" style={{ width: `${value ?? 0}%` }} />
    </div>}
  </div>;
}

export function StatsPanel({ task, findings }: { task: AgentTask; findings: AgentFinding[] | null }) {
  const [now, setNow] = useState(Date.now);
  const running = isTaskRunning(task.status);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  const v2 = isV2Task(task);
  const confirmed = useMemo(() => findings?.filter(item => findingGroup(item, false) === "confirmed").length, [findings]);
  const index = phases.findIndex(([key]) => key === task.current_phase);
  const cache = percent(task.tokens_cached, task.tokens_prompt);
  const tokenTotal = (v2 && task.tokens_prompt + task.tokens_completion) || task.tokens_used || 0;
  return <section aria-label="审计进度" className="space-y-3">
    {v2 && <ol aria-label="审计阶段" className="grid grid-cols-3 gap-x-3 gap-y-2 rounded-lg border border-border bg-card p-3 sm:grid-cols-6">
      {phases.map(([key, label], position) => {
        const done = task.status === "completed" || position < index;
        const current = !done && position === index;
        return <li key={key} aria-current={current ? "step" : undefined} className={cn("flex items-center gap-1.5 text-xs text-muted-foreground", current && "font-semibold text-primary", done && "text-foreground")}>
          <span className={cn("grid size-5 shrink-0 place-items-center rounded-full border border-border font-mono text-[10px]",
            done && "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300", current && "border-primary bg-primary/10")}>
            {done ? <Check className="size-3" /> : position + 1}
          </span><span>{label}</span>
        </li>;
      })}
    </ol>}
    <div className={cn("grid grid-cols-2 gap-2.5", v2 ? "xl:grid-cols-5" : "md:grid-cols-3")}>
      {v2 && <>
        <Metric icon={<Layers3 size={15} />} label="切片覆盖率" value={percent(task.slices_completed, task.slices_total)}>
          {task.slices_completed} <span className="text-sm text-muted-foreground">/ {task.slices_total}</span>
        </Metric>
        <Metric icon={<ListChecks size={15} />} label="SAST 信号消化率" value={percent(task.signals_triaged, task.signals_total)}>
          {task.signals_triaged} <span className="text-sm text-muted-foreground">/ {task.signals_total}</span>
        </Metric>
      </>}
      <Metric icon={<ShieldCheck size={15} />} label={v2 ? "已确证高置信" : "历史已验证"} foot={v2 ? `Critic 拦截误报 ${task.findings_rejected_fp}` : `发现总数 ${task.findings_count}`}>
        {v2 ? confirmed ?? "—" : task.verified_count}
      </Metric>
      <Metric icon={<Coins size={15} />} label="Token 用量" foot={v2 ? `Prompt 缓存命中率 ${cache === null ? "—" : cache + "%"}` : undefined}>
        <span title={v2 ? `Prompt ${task.tokens_prompt} / Completion ${task.tokens_completion} / Cached ${task.tokens_cached}` : undefined}>{tokenTotal.toLocaleString()}</span>
      </Metric>
      <Metric icon={<Clock3 size={15} />} label="耗时" foot={v2 && task.estimated_cost_usd != null ? `预估费用 $${task.estimated_cost_usd.toFixed(3)}` : undefined}>
        {elapsedTime(task, now)}
      </Metric>
    </div>
  </section>;
}
