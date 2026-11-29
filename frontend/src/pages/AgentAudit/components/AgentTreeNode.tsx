import { useState } from "react";
import { ChevronDown, ChevronRight, Layers3 } from "lucide-react";
import { cn } from "@/shared/utils/utils";
import type { AgentTreeNodeItemProps } from "../types";
import type { AuditSlice } from "@/shared/api/agentTasks";
import { statusLabels } from "../workbench";
import { Tag } from "./WorkbenchUI";

const roleColors: Record<string, string> = {
  orchestrator: "bg-violet-500/10 text-violet-700 dark:text-violet-300",
  architect: "bg-sky-500/10 text-sky-700 dark:text-sky-300",
  hunter: "bg-amber-500/10 text-amber-700 dark:text-amber-300",
  critic: "bg-rose-500/10 text-rose-700 dark:text-rose-300",
  verifier: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
};

type NodeProps = AgentTreeNodeItemProps & { slices?: Map<string, AuditSlice>; onSlice?: (id: string) => void };

export function AgentTreeNodeItem({ node, depth = 0, selectedId, onSelect, slices, onSlice }: NodeProps) {
  const [expanded, setExpanded] = useState(true);
  const role = node.role || node.agent_type;
  const roleKey = role?.toLowerCase() ?? "";
  const color = roleColors[roleKey] ?? (roleKey.includes("hunt") ? roleColors.hunter : "bg-muted");
  const slice = node.slice_id && slices?.get(node.slice_id);
  return <li>
    <div className={cn("rounded-md border px-2 py-1", selectedId === node.agent_id ? "border-primary/50 bg-primary/5" : "border-transparent hover:bg-muted/50")}>
      <div className="flex items-start gap-1">
        {!!node.children?.length && <button type="button" aria-label={`${expanded ? "折叠" : "展开"} ${node.agent_name}`} aria-expanded={expanded} onClick={() => setExpanded(!expanded)} className="mt-1 rounded">
          {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        </button>}
        <button type="button" aria-pressed={selectedId === node.agent_id} onClick={() => onSelect(node.agent_id)} className="min-w-0 flex-1 rounded py-1 text-left">
          <span className="flex items-center gap-1.5">
            <span className={cn("size-2 shrink-0 rounded-full bg-muted-foreground/50", ["running", "completed"].includes(node.status) && "bg-emerald-500", node.status === "failed" && "bg-rose-500")} />
            <strong className="break-all text-sm font-medium">{node.agent_name || node.agent_id}</strong>
          </span>
          <span className="mt-1 flex flex-wrap items-center gap-1.5"><Tag className={color}>{role || "Agent"}</Tag>
            <span className="text-xs text-muted-foreground">{statusLabels[node.status] ?? node.status}</span></span>
          <span className="mt-1 block text-xs tabular-nums text-muted-foreground">{node.iterations ?? 0} 轮 / {(node.tokens_used ?? 0).toLocaleString()} tokens</span>
        </button>
      </div>
      {slice && onSlice && <button type="button" className="inline-flex max-w-full items-center gap-1 rounded text-xs text-primary hover:underline" onClick={() => onSlice(slice.id)}>
        <Layers3 size={12} /><span className="truncate">{slice.title || slice.slice_key}</span>
      </button>}
    </div>
    {expanded && !!node.children?.length && <ul className={cn("border-l border-border", depth < 3 && "ml-2 pl-1.5")}>
      {node.children.map(child => <AgentTreeNodeItem key={child.agent_id} node={child} depth={depth + 1} selectedId={selectedId} onSelect={onSelect} slices={slices} onSlice={onSlice} />)}
    </ul>}
  </li>;
}
