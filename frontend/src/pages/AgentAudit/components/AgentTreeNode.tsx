import { useTranslation } from "react-i18next";
import { useState } from "react";
import { Bug, ChevronDown, Layers3, Repeat2 } from "lucide-react";
import { cn } from "@/shared/utils/utils";
import type { AgentTreeNodeItemProps } from "../types";
import type { AuditSlice } from "@/shared/api/agentTasks";
import { formatTitle } from "../utils";
import { statusLabels } from "../workbench";

type NodeProps = AgentTreeNodeItemProps & { slices?: Map<string, AuditSlice>; onSlice?: (id: string) => void; isLast?: boolean };

export function AgentTreeNodeItem({ node, depth = 0, selectedId, onSelect, slices, onSlice, isLast }: NodeProps) {
  const { t: translate } = useTranslation();
  const [expanded, setExpanded] = useState(true);
  const name = formatTitle(node.agent_name) || node.agent_id;
  const slice = node.slice_id ? slices?.get(node.slice_id) : undefined;
  const running = node.status === "running";
  const superseded = node.status === "superseded";
  const status = statusLabels[node.status] ?? node.status;
  return <li className="relative pt-1.5">
    {depth > 0 && <>
      <span aria-hidden="true" className={cn("absolute -left-3 top-0 border-l-2 border-border", isLast ? "h-6" : "bottom-0")} />
      <span aria-hidden="true" className="absolute -left-3 top-6 w-3 border-t-2 border-border" />
    </>}
    <div className={cn("rounded-md border border-border bg-card px-2 transition-colors hover:border-primary/45",
      running && "border-emerald-500/50 bg-emerald-500/10", node.status === "completed" && "border-emerald-500/30",
      superseded && "text-muted-foreground",
      node.status === "failed" && "border-rose-500/45 bg-rose-500/5")}>
      <div className="flex items-center gap-1">
        {!!node.children?.length && <button type="button" aria-label={`${expanded ? translate("common:collapse") : translate("common:expand")} ${name}`} aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className="rounded p-0.5 text-muted-foreground hover:text-primary">
          <ChevronDown className={cn("size-3.5 transition-transform", !expanded && "-rotate-90")} />
        </button>}
        <button type="button" aria-pressed={selectedId === node.agent_id} onClick={() => onSelect(node.agent_id)} title={`${name} / ${status}`}
          className="flex min-w-0 flex-1 items-center gap-2 rounded py-2 text-left font-mono">
          <span className={cn("relative size-2 shrink-0 rounded-full bg-muted-foreground/50", (running || node.status === "completed") && "bg-emerald-500", node.status === "failed" && "bg-rose-500", superseded && "bg-slate-400")}>
            {running && <span className="absolute inset-0 rounded-full bg-emerald-500 motion-safe:animate-ping" />}
          </span>
          <strong className="min-w-0 flex-1 truncate text-xs font-medium">{name}</strong><span className={superseded ? "text-[10px]" : "sr-only"}>{status}</span>
          <span title={translate("agent:rounds", { value1: node.iterations ?? 0 })} className="inline-flex items-center gap-1 rounded border border-border bg-background px-1 text-[10px] tabular-nums text-muted-foreground">
            <Repeat2 className="size-3" />{node.iterations ?? 0}<span className="sr-only">{translate("agent:roundUnit")}</span>
          </span>
          {!!node.findings_count && <span className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/10 px-1 text-[10px] text-rose-700 dark:text-rose-300">
            <Bug className="size-3" />{node.findings_count}<span className="sr-only">{translate("agent:findingCountUnit")}</span>
          </span>}
        </button>
      </div>
      {node.slice_id && onSlice && <button type="button" className="mb-1.5 inline-flex max-w-full items-center gap-1 rounded text-[11px] text-primary hover:underline" onClick={() => onSlice(node.slice_id!)}>
        <Layers3 className="size-3 shrink-0" /><span className="truncate">{formatTitle(slice?.title || slice?.slice_key || node.slice_id)}</span>
      </button>}
    </div>
    {expanded && !!node.children?.length && <ul className="pl-5">
      {node.children.map((child, index) => <AgentTreeNodeItem key={child.agent_id} node={child} depth={depth + 1} isLast={index === node.children.length - 1}
        selectedId={selectedId} onSelect={onSelect} slices={slices} onSlice={onSlice} />)}
    </ul>}
  </li>;
}
