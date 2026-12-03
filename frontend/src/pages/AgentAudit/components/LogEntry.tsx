import { uiLocale } from "@/i18n";
import { useTranslation } from "react-i18next";
import { memo, useId, useState } from "react";
import { ArrowDownRight, ArrowRight, Bot, CheckCircle2, ChevronDown, Copy, Loader2, ShieldCheck, XCircle, Zap } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { cn, copyToClipboard } from "@/shared/utils/utils";
import { LOG_TYPE_CONFIG, SEVERITY_COLORS } from "../constants";
import { traceLabels } from "../trace";
import type { LogEntryProps } from "../types";
import { formatTitle } from "../utils";

const eventTags: Record<string, keyof typeof LOG_TYPE_CONFIG> = {
  phase_start: "PHASE", phase_complete: "PHASE", agent_start: "AGENT", agent_complete: "AGENT",
  dispatch: "AGENT", dispatch_complete: "AGENT", node_start: "AGENT", node_end: "AGENT", node_complete: "AGENT",
  finding: "VULN", finding_new: "VULN", finding_rejected_fp: "CRITIC", finding_update: "CRITIC",
  finding_false_positive: "CRITIC", finding_verified: "VERIFY", slice_update: "SLICE", slice_complete: "SLICE",
  architecture_plan: "BOARD", note_recorded: "BOARD", warning: "WARN", error: "ERROR", agent_error: "ERROR", task_error: "ERROR",
};

const toolStates = {
  running: { label: "Running", icon: Loader2, color: "border-amber-500/35 bg-amber-500/10 text-amber-700 dark:text-amber-300" },
  completed: { label: "Done", icon: CheckCircle2, color: "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" },
  failed: { label: "Failed", icon: XCircle, color: "border-rose-500/35 bg-rose-500/10 text-rose-700 dark:text-rose-300" },
};

const timeOptions = { hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit" } as const;
const timeFormats = {
  "zh-CN": new Intl.DateTimeFormat("zh-CN", timeOptions),
  "en-US": new Intl.DateTimeFormat("en-US", timeOptions),
};

const PREVIEW_CHARS = 2_000;

function LogContent({ text, className }: { text: string; className?: string }) {
  const { t } = useTranslation();
  const [full, setFull] = useState(false);
  const id = useId();
  const long = text.length > PREVIEW_CHARS;
  async function copy() {
    try {
      await copyToClipboard(text);
      toast.success(t("common:copiedToClipboard"));
    } catch {
      toast.error(t("agent:copyFailed"));
    }
  }
  return <div className={className}>
    <pre id={id} className="audit-terminal text-xs">{(long && !full ? text.slice(0, PREVIEW_CHARS) : text) || "—"}</pre>
    {text && <div className="mt-1 flex items-center gap-1">
      {long && <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" aria-expanded={full} aria-controls={id}
        onClick={() => setFull(value => !value)}>{t(full ? "agent:collapse" : "agent:showFullContent")}</Button>}
      <Button type="button" variant="ghost" size="sm" className="h-6 gap-1 px-2 text-xs [&_svg]:size-3" onClick={copy}>
        <Copy aria-hidden="true" />{t("common:copy")}
      </Button>
    </div>}
  </div>;
}

export const LogEntry = memo(function LogEntry({ row, call, agentId, agentName, finding, onAgent, onFinding }: LogEntryProps) {
  const { t: translate } = useTranslation();
  const [open, setOpen] = useState(false);
  const detailId = useId();
  const event = row.kind === "event" ? row : undefined;
  const thought = row.kind === "reasoning" ? row : undefined;
  const eventType = row.eventType === "artifact_submitted" && event?.artifactType ? event.artifactType : row.eventType;
  const tag = call ? "TOOL" : thought ? (thought.channel === "thinking" ? "OUTPUT" : "THINK") : eventTags[eventType] ?? "INFO";
  const { icon: Icon, card } = LOG_TYPE_CONFIG[tag];
  const label = traceLabels[eventType] ?? traceLabels[row.eventType] ?? formatTitle(eventType);
  const title = call ? formatTitle(call.name) || translate("common:toolCalls") : thought ? (tag === "THINK" ? translate("agent:reasoningTrace") : translate("agent:agentOutput"))
    : formatTitle(event?.text === "submit_artifact" ? "" : event?.text ?? "") || (tag === "VULN" && formatTitle(finding?.title ?? "")) || label;
  const timestamp = call?.started ?? row.timestamp;
  const time = timestamp ? Date.parse(timestamp) : NaN;
  const toolState = call && toolStates[call.status];
  const tier = event?.verificationTier?.replace(/^tier_([abc])_.+$/, (_, letter: string) => `Tier ${letter.toUpperCase()}`);
  const status = event?.verdict || [event?.verificationStatus, tier].filter(Boolean).join(" / ");
  const StatusIcon = event?.verdict === "rejected_fp" ? XCircle : event?.verdict === "downgraded" ? ArrowDownRight : ShieldCheck;
  const expandable = !!(call || event?.detail || event?.findingId);
  const severity = (event?.severity ?? (tag === "VULN" ? finding?.original_severity || finding?.severity : undefined))?.toLowerCase();
  const findingId = event?.findingId;
  return <li className={cn("rounded-lg border border-l-[3px] transition-colors", card)}>
    <div className="overflow-x-auto custom-scrollbar">
      <div className="audit-log-header relative flex items-center gap-2 px-3 py-2.5 font-mono text-[11px]">
        <Icon aria-hidden="true" className="size-4 shrink-0" />
        <span className="audit-log-tag shrink-0 rounded border px-1.5 py-0.5 font-bold tracking-wider">{tag}</span>
        <time dateTime={timestamp} className="shrink-0 tabular-nums text-muted-foreground">{Number.isFinite(time) ? timeFormats[uiLocale()].format(time) : "—"}</time>
        <Zap aria-hidden="true" className="size-3 shrink-0 text-muted-foreground/50" />
        <span className="audit-log-title min-w-0 flex-1 truncate text-xs font-medium text-foreground" title={title}>
          {title}{call?.input && <span className="ml-2 font-normal text-muted-foreground">{formatTitle(call.input.slice(0, 120).replace(/\s+/g, " ")).slice(0, 120)}</span>}
        </span>
        {toolState && <span title={toolState.label} className={cn("inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 uppercase", toolState.color)}>
          <toolState.icon className={cn("size-3", call?.status === "running" && "motion-safe:animate-spin")} /><span className="audit-tool-state">{toolState.label}</span>
        </span>}
        {status && <span title={status} className="audit-log-status audit-log-tag max-w-32 shrink-0 truncate rounded border px-1.5 py-0.5 uppercase">
          <StatusIcon className="audit-status-icon hidden size-3" /><span className="audit-status-text">{formatTitle(status)}</span>
        </span>}
        {agentId && <button type="button" onClick={() => onAgent(agentId)} title={agentName} aria-label={translate("agent:filterByNamedAgent", { agentName })}
          className="audit-agent-badge relative z-10 max-w-[8rem] shrink-0 truncate rounded border border-primary/35 bg-primary/10 px-1.5 py-0.5 font-semibold text-primary hover:bg-primary/20">
          <Bot className="audit-agent-icon hidden size-3" /><span className="audit-agent-name">{agentName}</span>
        </button>}
        {call?.duration != null && <span className="shrink-0 rounded border border-border bg-card px-1.5 py-0.5 tabular-nums text-muted-foreground">{call.duration} ms</span>}
        {severity && <span className={cn("shrink-0 rounded px-1.5 py-0.5 font-semibold uppercase", SEVERITY_COLORS[severity] ?? SEVERITY_COLORS.info)}>{formatTitle(severity)}</span>}
        {findingId && <button type="button" aria-label={translate("agent:viewEvidenceChain")} title={translate("agent:viewEvidenceChain")} onClick={() => onFinding(findingId)}
          className="relative z-10 inline-flex shrink-0 items-center gap-1 rounded border border-border bg-card px-1.5 py-0.5 text-primary hover:border-primary">
          <span className="audit-evidence-label">{translate("agent:viewEvidenceChain")}</span><ArrowRight className="size-3" />
        </button>}
        {expandable && <button type="button" aria-label={`${open ? translate("agent:collapse") : translate("common:expand")} ${title}`} aria-expanded={open} aria-controls={detailId}
          onClick={() => setOpen(!open)} className="grid size-6 shrink-0 place-items-center rounded border border-border bg-card text-muted-foreground after:absolute after:inset-0 hover:text-primary">
          <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
        </button>}
      </div>
    </div>
    {thought && <div className="relative mx-3 mb-3">
      <span aria-hidden="true" className="absolute inset-y-0 left-0 w-0.5 rounded-full bg-violet-500/60" />
      <p className="whitespace-pre-wrap break-words pl-3.5 text-sm leading-relaxed text-foreground">{thought.text}
        {thought.streaming && <span aria-label={translate("agent:streaming")} className="audit-cursor ml-1 inline-block h-4 w-1.5 rounded-sm bg-violet-500 align-middle" />}
      </p>
    </div>}
    {open && expandable && <div id={detailId} className="mx-3 mb-3 overflow-hidden rounded-md border border-border bg-card text-foreground motion-safe:animate-in motion-safe:fade-in-0">
      <div className="break-words border-b border-border bg-muted/50 px-3 py-1 font-mono text-[11px] tracking-wider text-muted-foreground">{call ? "Input / Output" : title}</div>
      {call ? <dl className="space-y-2 p-3 font-mono text-xs">
        <dt className="text-muted-foreground">Input</dt><dd><LogContent text={call.input} /></dd>
        <dt className="text-muted-foreground">Output</dt><dd><LogContent text={call.output} /></dd>
      </dl> : event?.reasoning ? <div className="space-y-2 p-3">
        <p className="whitespace-pre-wrap break-words text-sm">{event.reasoning}</p>
        <details><summary className="w-fit cursor-pointer rounded font-mono text-[11px] text-muted-foreground">{translate("agent:eventData")}</summary>
          <LogContent text={event.detail} className="mt-1" /></details>
      </div> : <LogContent text={event?.detail || title} className="p-3" />}
    </div>}
  </li>;
});

export default LogEntry;
