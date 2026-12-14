import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, FileCode2, GitPullRequest, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { updateAgentFinding, type AgentFinding, type EvidenceStep } from "@/shared/api/agentTasks";
import { cn } from "@/shared/utils/utils";
import { formatTitle } from "../utils";
import { Empty, EvidenceCode, FilterSelect, RecordFields, Severity, Tag } from "./WorkbenchUI";
import { findingGroup, groupLabels, locationLabel, orderedEvidence, severityLabels, statusLabels, tierLabel, verdictLabel, type FindingGroup } from "../workbench";

const roles: Record<string, string> = {
  source: "Source", propagator: "Propagator", sanitizer_bypass: "Sanitizer Bypass", sink: "Sink",
};

const triageActions = [
  { status: "confirmed", label: "agent:confirmVulnerability" },
  { status: "needs_review", label: "agent:suspiciousNeedsReview" },
  { status: "false_positive", label: "agent:markAsFalsePositive" },
  { status: "fixed", label: "agent:markAsFixed" },
] as const;

const emptyFilters = { search: "", severity: "", vulnerabilityType: "", status: "" };

export function EvidenceChainViewer({ steps }: { steps: EvidenceStep[] }) {
  const { t: translate } = useTranslation();
  return <section aria-label={translate("agent:crossFileEvidenceChain")} className="space-y-3">
    <h3 className="flex items-center gap-2 text-sm font-semibold"><GitPullRequest size={16} />{translate("agent:crossFileEvidenceChain")}</h3>
    <ol className="ml-2 space-y-3 border-l border-border">
      {orderedEvidence(steps).map((step, index) => <li key={`${step.step}-${index}`} className="relative pl-5">
        <span aria-hidden="true" className="absolute -left-[5px] top-2 size-2 rounded-full bg-primary ring-4 ring-card" />
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <Tag>{roles[step.role] ?? step.role}</Tag>
          <span className="break-all font-mono text-xs">{locationLabel(step.file_path, step.line_start, step.line_end)}</span>
          {step.symbol && <code className="break-all text-xs text-muted-foreground">{step.symbol}</code>}
        </div>
        {step.explanation && <p className="mt-1.5 whitespace-pre-wrap text-sm">{step.explanation}</p>}
        {step.code_snippet && <details className="mt-1">
          <summary className="w-fit cursor-pointer rounded py-1 text-xs font-medium text-primary">{translate("agent:viewCode")}</summary>
          <EvidenceCode code={step.code_snippet} start={step.line_start} />
        </details>}
      </li>)}
    </ol>
  </section>;
}

export function CriticReviewCard({ finding }: { finding: AgentFinding }) {
  const { t: translate } = useTranslation();
  const verdict = finding.critic_verdict;
  return <section className="space-y-3 rounded-lg border border-border bg-background/60 p-4">
    <div className="flex flex-wrap items-center gap-2">
      <h3 className="mr-auto flex items-center gap-2 text-sm font-semibold"><ShieldCheck size={16} />{translate("agent:criticReview")}</h3>
      <Tag className={verdict === "rejected_fp" ? "bg-amber-500/10" : verdict ? "bg-emerald-500/10" : ""}>{verdictLabel(verdict)}</Tag>
    </div>
    <dl className="flex flex-wrap gap-x-5 gap-y-2 text-xs">
      {finding.critic_confidence != null && <div><dt className="text-muted-foreground">{translate("agent:criticConfidence")}</dt><dd>{Math.round(finding.critic_confidence * 100)}%</dd></div>}
      {finding.hard_gate_passed != null && <div><dt className="text-muted-foreground">{translate("agent:hardgate")}</dt><dd>{finding.hard_gate_passed ? translate("common:passed") : translate("agent:failed")}</dd></div>}
      {finding.original_severity && <div><dt className="text-muted-foreground">{translate("agent:originalSeverity")}</dt><dd>{severityLabels[finding.original_severity] ?? finding.original_severity}</dd></div>}
    </dl>
    {finding.attack_preconditions && <div><h4 className="text-xs font-semibold text-muted-foreground">{translate("agent:attackPrerequisites")}</h4><p className="mt-1 whitespace-pre-wrap text-sm">{finding.attack_preconditions}</p></div>}
    {finding.critic_reasoning && <div><h4 className="text-xs font-semibold text-muted-foreground">{translate("agent:verdictRationale")}</h4><p className="mt-1 whitespace-pre-wrap text-sm">{finding.critic_reasoning}</p></div>}
    {!!finding.counter_evidence?.length && <div><h4 className="text-xs font-semibold text-muted-foreground">{translate("agent:counterevidenceCheck")}</h4>
      <ul className="mt-1 space-y-1">{finding.counter_evidence.map((check, i) => <li key={i} className="rounded border border-border px-3"><RecordFields record={check} /></li>)}</ul>
    </div>}
  </section>;
}

function VerificationCard({ finding, legacy, canTriage, refresh }: { finding: AgentFinding; legacy: boolean; canTriage: boolean; refresh: () => void }) {
  const { t: translate } = useTranslation();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  async function triage(status: string) {
    if (saving || legacy || !canTriage) return;
    setSaving(true);
    setError("");
    try {
      await updateAgentFinding(finding.task_id, finding.id, { status });
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : translate("agent:couldNotUpdateStatus"));
    } finally {
      setSaving(false);
    }
  }
  return <section className="space-y-3 rounded-lg border border-border bg-background/60 p-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><FileCode2 size={16} />{translate("agent:verificationAndRemediation")}</h3>
      <Tag>{tierLabel(finding.verification_tier, legacy)}</Tag>
    </div>
    {finding.poc_code && <details><summary className="cursor-pointer rounded text-sm">{translate("agent:verificationScriptPoc")}</summary>
      <EvidenceCode code={finding.poc_code} />
    </details>}
    {!!finding.poc_steps?.length && <div><h4 className="text-xs font-semibold text-muted-foreground">{translate("agent:verificationSteps")}</h4>
      <ol className="mt-1 list-decimal space-y-1 pl-5 text-sm">{finding.poc_steps.map((step, idx) => <li key={idx} className="whitespace-pre-wrap">{step}</li>)}</ol>
    </div>}
    {finding.poc_output && <details><summary className="cursor-pointer rounded text-sm">{translate("agent:sandboxOutput")}</summary>
      <pre className="mt-2 max-h-60 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted p-3 text-xs">{finding.poc_output}</pre>
    </details>}
    {(finding.fix_description || finding.suggestion) && <div><h4 className="text-xs font-semibold text-muted-foreground">{translate("common:remediation")}</h4>
      <p className="mt-1 whitespace-pre-wrap text-sm">{finding.fix_description || finding.suggestion}</p></div>}
    {finding.fix_code && <details><summary className="cursor-pointer rounded text-sm">{translate("agent:fixDiff")}</summary><EvidenceCode code={finding.fix_code} diff /></details>}
    <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
      <span className="mr-auto text-xs text-muted-foreground">{translate("agent:manualTriage")} <strong className="font-medium text-foreground">{statusLabels[finding.status] ?? finding.status}</strong></span>
      {!legacy && canTriage && triageActions.map(({ status, label }) =>
        <Button key={status} size="sm" variant="outline" className="h-7 px-2 text-xs" disabled={saving || finding.status === status} onClick={() => void triage(status)}>
          {finding.status === status && <Check size={12} />}{translate(label)}
        </Button>)}
    </div>
    {error && <p role="alert" className="text-sm text-destructive">{translate("common:updateFailed")} {error}</p>}
  </section>;
}

export function FindingsPanel({ findings, legacy, canTriage, focusId, refresh }: {
  findings: AgentFinding[]; legacy: boolean; canTriage: boolean; focusId: string | null; refresh: () => void;
}) {
  const { t: translate } = useTranslation();
  const focused = focusId ? findings.find(item => item.id === focusId || item.candidate_id === focusId) : undefined;
  const linked = useRef<HTMLElement>(null);
  useEffect(() => { linked.current?.scrollIntoView?.({ block: "nearest" }); }, [focused?.id]);
  const [chosenGroup, setGroup] = useState<FindingGroup | null>(null);
  const [filters, setFilters] = useState(emptyFilters);
  const [openId, setOpenId] = useState<string | null>();
  const { search, severity, vulnerabilityType, status } = filters;
  const keyword = search.trim().toLowerCase();
  const hasFilters = Boolean(keyword || severity || vulnerabilityType || status || chosenGroup);
  const vulnerabilityTypes = useMemo(() => (
    [...new Set(findings.map(finding => finding.vulnerability_type).filter(Boolean))].sort((a, b) => a.localeCompare(b))
  ), [findings]);
  function changeFilter(key: keyof typeof filters, value: string) {
    setFilters(previous => ({ ...previous, [key]: value }));
    setOpenId(undefined);
  }
  function clearFilters() {
    setFilters(emptyFilters);
    setGroup(null);
    setOpenId(undefined);
  }
  const groups = useMemo(() => {
    const result: Record<FindingGroup, AgentFinding[]> = { confirmed: [], review: [], rejected: [] };
    for (const finding of findings) {
      if (severity && severity !== finding.severity) continue;
      if (vulnerabilityType && vulnerabilityType !== finding.vulnerability_type) continue;
      if (status && status !== (finding.status === "open" ? "new" : finding.status)) continue;
      if (keyword && ![finding.title, finding.file_path, finding.cwe_id, finding.vulnerability_type, finding.description]
        .some(field => field?.toLowerCase().includes(keyword))) continue;
      result[findingGroup(finding, legacy)].push(finding);
    }
    return result;
  }, [findings, legacy, severity, vulnerabilityType, status, keyword]);
  const available: FindingGroup[] = legacy ? ["confirmed", "review"] : ["confirmed", "review", "rejected"];
  const group = chosenGroup ?? (focused && available.find(key => groups[key].includes(focused))) ?? available.find(key => groups[key].length) ?? "confirmed";
  const items = groups[group];
  const initial = focusId && !focused && !chosenGroup ? undefined : items.find(item => item.id === focused?.id) ?? items[0];
  const expanded = openId === undefined ? initial?.id : openId;

  return <div className="space-y-4">
    {focusId && !focused && <div role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
      {translate("agent:linkedFindingHasNotLoaded")}<button type="button" onClick={refresh} className="rounded px-1 text-primary hover:underline">{translate("agent:refreshFindings")}</button>
    </div>}
    <div className="flex flex-wrap items-center gap-2">
      <div aria-label={translate("agent:findingGroups")} role="group" className="flex flex-wrap gap-1.5">
        {available.map(key => <button key={key} type="button" aria-pressed={group === key}
          className={cn("rounded-full border border-border px-3 py-1.5 text-xs transition-colors hover:bg-muted", group === key && "border-primary/50 bg-primary/10 font-semibold")}
          onClick={() => { setGroup(key); setOpenId(undefined); }}>
          {legacy && key === "confirmed" ? translate("common:verified") : groupLabels[key]} <span className="ml-1 font-mono tabular-nums">{groups[key].length}</span>
        </button>)}
      </div>
      <Input type="search" aria-label={translate("agent:searchFindings")} placeholder={translate("agent:searchFindings")}
        value={search} onChange={e => changeFilter("search", e.target.value)} className="h-9 flex-[1_1_12rem] px-3 py-1 text-sm" />
      <FilterSelect aria-label={translate("agent:severity")} value={severity} onChange={e => changeFilter("severity", e.target.value)}>
        <option value="">{translate("agent:allSeverities")}</option>
        {Object.entries(severityLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </FilterSelect>
      <FilterSelect aria-label={translate("agent:vulnerabilityType")} value={vulnerabilityType} onChange={e => changeFilter("vulnerabilityType", e.target.value)}>
        <option value="">{translate("audit:allTypes")}</option>
        {vulnerabilityTypes.map(type => <option key={type} value={type}>{type}</option>)}
      </FilterSelect>
      <FilterSelect aria-label={translate("audit:triageStatus")} value={status} onChange={e => changeFilter("status", e.target.value)}>
        <option value="">{translate("agent:allTriageStatuses")}</option>
        <option value="new">{translate("agent:newOrOpen")}</option>
        {triageActions.map(action => <option key={action.status} value={action.status}>{statusLabels[action.status]}</option>)}
      </FilterSelect>
      {hasFilters && <Button type="button" size="sm" variant="ghost" onClick={clearFilters}>{translate("agent:clearFilters")}</Button>}
    </div>
    {items.length === 0 && <Empty>{findings.length ? translate("agent:noFindingsMatchTheseFilters") : translate("agent:noFindingsYet")}</Empty>}
    <div className="space-y-2">
      {items.map(item => {
        const open = expanded === item.id;
        return <article key={item.id} ref={item.id === focused?.id ? linked : undefined} className={cn("min-w-0 overflow-hidden rounded-lg border border-border bg-card", open && "border-primary/35")}>
          <button type="button" aria-expanded={open} aria-controls={`finding-${item.id}`} className="flex w-full items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-muted/40 focus-visible:-outline-offset-2"
            onClick={() => setOpenId(open ? null : item.id)}>
            <div className="min-w-0 flex-1 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2"><Severity value={item.severity} /><strong className="break-words text-sm">{formatTitle(item.title) || translate("agent:vulnerabilityFindings")}</strong></div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                {item.cwe_id && <span>{item.cwe_id}</span>}
                <span className="break-all font-mono">{locationLabel(item.file_path, item.line_start, item.line_end)}</span>
                <span>{tierLabel(item.verification_tier, legacy)}</span>
              </div>
            </div>
            <ChevronDown className={cn("mt-0.5 size-4 shrink-0 text-muted-foreground motion-safe:transition-transform", open && "rotate-180")} />
          </button>
          {open && <div id={`finding-${item.id}`} className="space-y-4 border-t border-border p-4 motion-safe:animate-in motion-safe:fade-in-0">
            {item.description && <p className="whitespace-pre-wrap text-sm leading-relaxed">{item.description}</p>}
            {item.evidence_chain?.length ? <EvidenceChainViewer steps={item.evidence_chain} />
              : item.code_snippet && <EvidenceCode code={item.code_snippet} start={item.line_start ?? 1} />}
            {!legacy && <CriticReviewCard finding={item} />}
            <VerificationCard finding={item} legacy={legacy} canTriage={canTriage} refresh={refresh} />
          </div>}
        </article>;
      })}
    </div>
  </div>;
}
