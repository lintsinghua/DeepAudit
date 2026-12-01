import { useTranslation } from "react-i18next";
import i18n from "@/i18n";
import { useMemo } from "react";
import { ArrowRight, Braces, FileSearch, Fingerprint, Network, ShieldCheck } from "lucide-react";
import type { AgentTask, AuditBlackboardNote, AuditSastSignal } from "@/shared/api/agentTasks";
import { locationLabel } from "../workbench";
import { formatTitle } from "../utils";
import { Empty, RecordFields, Tag } from "./WorkbenchUI";

const categories = [
  { key: "defense_primitive", get title() { return i18n.t("agent:globalSecurityControls"); }, icon: ShieldCheck },
  { key: "taint_spec", get title() { return i18n.t("agent:customTaintSpecifications"); }, icon: Fingerprint },
  { key: "function_summary", get title() { return i18n.t("agent:functionSummaries"); }, icon: Braces },
  { key: "custom_rule", get title() { return i18n.t("agent:customRulesAndMatches"); }, icon: FileSearch },
];

function Entrypoints({ notes, extracted }: { notes: AuditBlackboardNote[]; extracted: unknown[] }) {
  const { t: translate } = useTranslation();
  const entries = notes.map(note => ({ title: note.note_key, payload: note.payload, agent: note.author_agent_id }));
  for (const value of extracted) {
    if (value == null) continue;
    const payload: Record<string, unknown> = typeof value === "object" && !Array.isArray(value)
      ? value as Record<string, unknown> : { name: String(value) };
    const title = String(payload.name ?? payload.route ?? payload.path ?? payload.file_path ?? translate("agent:entryPoints"));
    entries.push({ title, payload, agent: null });
  }
  if (!entries.length) return null;
  return <section className="space-y-2">
    <h3 className="flex items-center gap-2 text-sm font-semibold"><Network size={15} />{translate("agent:endpointList")}<Tag>{entries.length}</Tag></h3>
    <div className="overflow-x-auto rounded-lg border border-border">
      <table className="w-full text-left text-sm">
        <thead className="bg-muted/60 text-xs text-muted-foreground"><tr><th scope="col" className="p-2.5">{translate("agent:entryPoints")}</th><th scope="col" className="p-2.5">{translate("agent:sourceLocation")}</th><th scope="col" className="p-2.5">Agent</th></tr></thead>
        <tbody className="divide-y divide-border">{entries.map(({ title, payload, agent }, i) => {
          const path = payload.file_path ?? payload.path;
          const location = locationLabel(typeof path === "string" ? path : null, typeof payload.line_start === "number" ? payload.line_start : null);
          return <tr key={i} className="align-top"><td className="p-2.5">
            <details><summary className="cursor-pointer break-all rounded font-mono text-xs">{formatTitle(title)}</summary><RecordFields record={payload} /></details>
          </td><td className="break-all p-2.5 font-mono text-xs">{location || "—"}</td><td className="break-all p-2.5 text-xs text-muted-foreground">{agent || "—"}</td></tr>;
        })}</tbody>
      </table>
    </div>
  </section>;
}

export function SurfacePanel({ task, notes, signals, onSignal }: {
  task: AgentTask; notes: AuditBlackboardNote[]; signals: AuditSastSignal[] | null; onSignal: (id: string) => void;
}) {
  const { t: translate } = useTranslation();
  const summary = { ...task.attack_surface_summary };
  const extracted = summary.entrypoints ?? summary.entry_points;
  if (Array.isArray(extracted)) {
    delete summary.entrypoints;
    delete summary.entry_points;
  }
  const otherTypes = [...new Set(notes.map(n => n.note_type))].filter(type => type !== "entrypoint" && !categories.some(c => c.key === type));
  const sections = [...categories, ...otherTypes.map(key => ({ key, title: key, icon: Braces }))];
  const hitsByRule = useMemo(() => {
    const rules = new Map<string, AuditSastSignal[]>();
    for (const signal of signals ?? []) {
      const matches = rules.get(signal.rule_id);
      if (matches) matches.push(signal);
      else rules.set(signal.rule_id, [signal]);
    }
    return rules;
  }, [signals]);

  return <div className="space-y-4">
    {Object.keys(summary).length > 0 && <section className="rounded-lg border border-border p-4">
      <h3 className="mb-1 text-sm font-semibold">{translate("agent:attackSurfaceOverview")}</h3><RecordFields record={summary} />
    </section>}
    {task.repo_stats && Object.keys(task.repo_stats).length > 0 && <details className="rounded-lg border border-border p-3">
      <summary className="cursor-pointer rounded text-sm font-medium">{translate("agent:repositoryStatistics")}</summary><RecordFields record={task.repo_stats} />
    </details>}
    <Entrypoints notes={notes.filter(note => note.note_type === "entrypoint")} extracted={Array.isArray(extracted) ? extracted : []} />
    {!notes.length ? <Empty>{translate("agent:noSharedBlackboardEntriesYet")}</Empty> : sections.map(({ key, title, icon: Icon }) => {
      const entries = notes.filter(note => note.note_type === key);
      if (!entries.length) return null;
      return <section key={key} className="space-y-2">
        <h3 className="flex items-center gap-2 text-sm font-semibold"><Icon size={15} />{title}<Tag>{entries.length}</Tag></h3>
        {entries.map(note => {
          const ruleId = String(note.payload.rule_id ?? note.note_key);
          const hits = key === "custom_rule" && signals ? hitsByRule.get(ruleId) ?? [] : null;
          return <details key={note.id} className="rounded-lg border border-border bg-card p-3">
            <summary className="cursor-pointer rounded text-sm">
              <strong className="break-all font-medium">{formatTitle(note.note_key)}</strong>
              {hits && <span className="ml-2 text-xs text-muted-foreground">{hits.length} {translate("agent:linkedSignals")}</span>}
              {note.author_agent_id && <span className="ml-2 break-all text-xs text-muted-foreground">{note.author_agent_id}</span>}
            </summary>
            <RecordFields record={note.payload} />
            {!!hits?.length && <ul className="space-y-1 border-t border-border pt-2 text-xs">{hits.map(hit =>
              <li key={hit.id}><button type="button" onClick={() => onSignal(hit.id)} className="rounded py-1 text-left text-primary hover:underline">
                <code className="break-all">{locationLabel(hit.file_path, hit.line_start, hit.line_end)}</code> {formatTitle(hit.message)} <ArrowRight className="inline size-3" />
              </button></li>)}</ul>}
          </details>;
        })}
      </section>;
    })}
  </div>;
}
