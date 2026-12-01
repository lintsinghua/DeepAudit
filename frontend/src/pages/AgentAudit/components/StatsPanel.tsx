import { useTranslation } from "react-i18next";
import { useEffect, useState, type ReactNode } from "react";
import { ArrowRight, Check, Clock3, Coins, Layers3, ListChecks, ShieldCheck } from "lucide-react";
import type { AgentFinding, AgentTask } from "@/shared/api/agentTasks";
import { cn } from "@/shared/utils/utils";
import { auditTokens, elapsedTime, findingGroup, isV2Task, percent, phases } from "../workbench";
import { isTaskRunning } from "../utils";
import { SEVERITY_COLORS } from "../constants";

function Metric({ label, icon, children, foot, value }: {
  label: string; icon: ReactNode; children: ReactNode; foot?: ReactNode; value?: number | null;
}) {
  const { t: translate } = useTranslation();
  return <div className="min-w-0 rounded-lg border border-border bg-background px-2.5 py-1.5">
    <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">{icon}{label}</div>
    <div className="mt-0.5 flex items-baseline justify-between gap-1 font-mono tabular-nums">
      <strong className="text-sm">{children}</strong>{value !== undefined && <span className="text-[11px] text-muted-foreground">{value === null ? "—" : `${value}%`}</span>}
    </div>
    {foot && <p className="text-[11px] text-muted-foreground">{foot}</p>}
    {value !== undefined && <div role="meter" aria-label={label} aria-valuenow={value ?? undefined} aria-valuetext={value === null ? translate("agent:denominatorUnavailable") : `${value}%`} aria-valuemin={0} aria-valuemax={100} className="mt-1 h-1 overflow-hidden rounded-full bg-muted">
      <div className="h-full rounded-full bg-primary motion-safe:transition-[width]" style={{ width: `${value ?? 0}%` }} />
    </div>}
  </div>;
}

export function StatsPanel({ task, findings, onFindings }: { task: AgentTask; findings: AgentFinding[] | null; onFindings: () => void }) {
  const { t: translate } = useTranslation();
  const [now, setNow] = useState(Date.now);
  const v2 = isV2Task(task);
  const running = v2 && isTaskRunning(task.status);
  useEffect(() => {
    if (!running) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  const index = phases.findIndex(([key]) => key === task.current_phase);
  const cache = percent(task.tokens_cached, task.tokens_prompt);
  const progress = Math.min(100, Math.max(0, Math.round(task.progress_percentage || 0)));
  const confirmed = findings?.filter(item => findingGroup(item, !v2) === "confirmed").length;
  const severities = [
    { key: "critical", label: "CRIT", count: task.critical_count, color: "bg-rose-500" },
    { key: "high", label: "HIGH", count: task.high_count, color: "bg-orange-500" },
    { key: "medium", label: "MED", count: task.medium_count, color: "bg-amber-500" },
    { key: "low", label: "LOW", count: task.low_count, color: "bg-sky-500" },
  ];
  return <section aria-label={translate("common:auditProgress")} className="custom-scrollbar shrink-0 space-y-2 bg-card p-3 leading-tight lg:max-h-[42%] lg:overflow-y-auto">
    <div className="flex items-center gap-2.5 rounded-lg border border-border bg-background p-2">
      <div role="progressbar" aria-label={translate("agent:taskProgress")} aria-valuenow={progress} aria-valuemin={0} aria-valuemax={100} className="relative grid size-11 shrink-0 place-items-center">
        <svg aria-hidden="true" viewBox="0 0 44 44" className="absolute inset-0 size-full -rotate-90 fill-none stroke-[4]">
          <circle cx="22" cy="22" r="18" className="stroke-border" />
          <circle cx="22" cy="22" r="18" pathLength="100" strokeDasharray="100" strokeDashoffset={100 - progress} strokeLinecap="round" className="stroke-primary motion-safe:transition-[stroke-dashoffset]" />
        </svg>
        <strong className="font-mono text-[10px] tabular-nums">{progress}%</strong>
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-1">
          <span className="truncate text-xs font-semibold">{phases[index]?.[1] || task.current_phase || translate("common:auditProgress")}</span>
          {task.security_score != null && <span className="inline-flex shrink-0 items-center gap-1 rounded border border-primary/30 bg-primary/10 px-1.5 text-[10px] text-primary">
            <ShieldCheck className="size-3" />{translate("common:securityScore")} {task.security_score}
          </span>}
        </div>
        {v2 && <>
          <ol aria-label={translate("agent:auditPhase")} className="my-1 flex items-center gap-1">
            {phases.map(([key, label], position) => {
              const done = task.status === "completed" || position < index;
              const current = !done && position === index;
              return <li key={key} aria-current={current ? "step" : undefined} title={label} className={cn("flex h-3.5 flex-1 items-center justify-center rounded-sm border border-border bg-muted text-[9px] text-muted-foreground",
                done && "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300", current && "border-primary/50 bg-primary/15 text-primary")}>
                <span className="sr-only">{label}</span>{done ? <Check className="size-2.5" /> : position + 1}
              </li>;
            })}
          </ol>
          <span className="block text-[10px] text-muted-foreground">{translate("agent:promptCacheHitRate")} {cache === null ? "—" : `${cache}%`}</span>
        </>}
      </div>
    </div>
    <div className="grid grid-cols-2 gap-1.5">
      {v2 && <>
        <Metric icon={<Layers3 size={12} />} label={translate("agent:sliceCoverage")} value={percent(task.slices_completed, task.slices_total)}>{task.slices_completed} / {task.slices_total}</Metric>
        <Metric icon={<ListChecks size={12} />} label={translate("agent:sastSignalTriageRate")} value={percent(task.signals_triaged, task.signals_total)}>{task.signals_triaged} / {task.signals_total}</Metric>
      </>}
      <Metric icon={<Coins size={12} />} label={translate("agent:tokenUsage")}>
        <span title={v2 ? `Prompt ${task.tokens_prompt} / Completion ${task.tokens_completion} / Cached ${task.tokens_cached}` : undefined}>{auditTokens(task).toLocaleString()}</span>
      </Metric>
      <Metric icon={<Clock3 size={12} />} label={translate("agent:elapsedTime")} foot={v2 && task.estimated_cost_usd != null ? translate("agent:estimatedCost", { value1: task.estimated_cost_usd.toFixed(3) }) : undefined}>{elapsedTime(task, now)}</Metric>
    </div>
    <button type="button" onClick={onFindings} aria-label={translate("agent:viewVulnerabilitiesAndEvidenceChainsBySeverity")} className="block w-full space-y-1.5 rounded-lg border border-rose-500/25 bg-rose-500/5 p-2 text-left font-mono hover:border-rose-500/50">
      <span className="flex items-center justify-between gap-1 text-[11px]">
        <strong>{translate("agent:findings")} {task.findings_count}</strong>
        <span className="text-muted-foreground">{v2 ? translate("agent:confirmed") : translate("agent:verifiedInLegacyAudit")} {confirmed ?? task.verified_count}</span>
        {v2 && <span className="text-cyan-700 dark:text-cyan-300">{translate("agent:criticRejectedFalsePositives")} {task.findings_rejected_fp}</span>}<ArrowRight className="size-3" />
      </span>
      <span aria-hidden="true" className="flex h-1 overflow-hidden rounded-full bg-muted">
        {severities.filter(s => s.count > 0).map(s => <span key={s.key} className={s.color} style={{ flex: s.count }} />)}
      </span>
      <span className="flex gap-1 text-[10px] font-semibold tabular-nums">{severities.map(s =>
        <span key={s.key} className={cn("flex-1 rounded px-1 py-0.5 text-center", SEVERITY_COLORS[s.key])}>{s.label} {s.count}</span>)}</span>
    </button>
  </section>;
}
