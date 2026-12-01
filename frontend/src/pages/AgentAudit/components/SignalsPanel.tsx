import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import type { AuditSastSignal } from "@/shared/api/agentTasks";
import { Button } from "@/components/ui/button";
import { Empty, EvidenceCode, FilterSelect, Severity, Tag } from "./WorkbenchUI";
import { locationLabel, statusLabels } from "../workbench";
import { formatTitle } from "../utils";

const tools = ["semgrep", "bandit", "gitleaks", "osv-scanner", "joern", "codeql", "custom_rule"];
const triageStatuses = ["confirmed", "false_positive", "duplicate", "pending"];

function SignalRow({ item, focused, onFinding }: { item: AuditSastSignal; focused: boolean; onFinding: (id: string) => void }) {
  const { t: translate } = useTranslation();
  const findingId = item.linked_finding_id;
  const linked = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (focused && linked.current) {
      linked.current.open = true;
      linked.current.scrollIntoView?.({ block: "nearest" });
    }
  }, [focused]);
  return <details ref={linked} className="rounded-lg border border-border bg-card p-3.5">
      <summary className="cursor-pointer rounded">
        <span className="inline-flex flex-wrap items-center gap-2 align-middle"><Severity value={item.severity} /><strong className="break-all font-mono text-sm">{item.rule_id}</strong><Tag>{statusLabels[item.triage_status] ?? item.triage_status}</Tag></span>
        <span className="mt-2 block break-words text-sm">{formatTitle(item.message)}</span>
        <code className="block break-all text-xs leading-6 text-muted-foreground">{locationLabel(item.file_path, item.line_start, item.line_end)}</code>
      </summary>
      <div className="mt-2 space-y-2 border-t border-border pt-2">
        {item.cwe_id && <Tag>{item.cwe_id}</Tag>}
        {item.cluster_key && <p className="break-all text-xs text-muted-foreground">{translate("agent:signalCluster")} {item.cluster_key}</p>}
        {item.snippet && <EvidenceCode code={item.snippet} start={item.line_start ?? 1} />}
        {findingId && <Button size="sm" variant="outline" onClick={() => onFinding(findingId)}>{translate("agent:viewLinkedFinding")}</Button>}
      </div>
    </details>;
}

export function SignalsPanel({ signals, focusId, onFinding }: { signals: AuditSastSignal[]; focusId: string | null; onFinding: (id: string) => void }) {
  const { t: translate } = useTranslation();
  const [tool, setTool] = useState(() => signals.find(s => s.id === focusId)?.tool_name ?? "");
  const [status, setStatus] = useState("");
  const [limit, setLimit] = useState(() => Math.max(50, signals.filter(s => s.tool_name === tool).findIndex(s => s.id === focusId) + 1));
  const filtered = useMemo(() => signals.filter(item => (!tool || tool === item.tool_name) && (!status || status === item.triage_status)), [signals, tool, status]);
  const grouped = useMemo(() => {
    const groups = new Map<string, AuditSastSignal[]>();
    for (const item of filtered.slice(0, limit)) {
      const group = groups.get(item.tool_name);
      if (group) group.push(item);
      else groups.set(item.tool_name, [item]);
    }
    return groups;
  }, [filtered, limit]);
  return <section className="space-y-3">
    <div className="flex flex-wrap items-center gap-2">
      <FilterSelect aria-label={translate("agent:signalSource")} value={tool} onChange={e => { setTool(e.target.value); setLimit(50); }}>
        <option value="">{translate("agent:allTools")}</option>
        {[...new Set([...tools, ...signals.map(item => item.tool_name)])].map(name => <option key={name}>{name}</option>)}
      </FilterSelect>
      <FilterSelect aria-label={translate("agent:signalTriageStatus")} value={status} onChange={e => { setStatus(e.target.value); setLimit(50); }}>
        <option value="">{translate("agent:allTriageStatuses")}</option>
        {[...new Set([...triageStatuses, ...signals.map(item => item.triage_status)])].map(key => <option key={key} value={key}>{statusLabels[key] ?? key}</option>)}
      </FilterSelect>
      <span className="ml-auto text-xs text-muted-foreground">{filtered.length} {translate("agent:signalCountUnit")}</span>
    </div>
    {!filtered.length && <Empty>{signals.length ? translate("agent:noSignalsMatchTheseFilters") : translate("agent:noSastSignalsYet")}</Empty>}
    {Array.from(grouped, ([name, items]) => <section key={name} className="space-y-2">
      <h3 className="font-mono text-sm font-semibold">{name}</h3>
      {items.map(item => <SignalRow key={item.id} item={item} focused={item.id === focusId} onFinding={onFinding} />)}
    </section>)}
    {filtered.length > limit && <Button variant="outline" size="sm" onClick={() => setLimit(limit + 50)}>{translate("agent:showMoreSignals")}</Button>}
  </section>;
}
