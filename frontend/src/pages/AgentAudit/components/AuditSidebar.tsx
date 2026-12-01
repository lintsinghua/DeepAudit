import { useTranslation } from "react-i18next";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Bot, ChevronDown, GitFork, Layers3 } from "lucide-react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { AuditSlice } from "@/shared/api/agentTasks";
import { cn } from "@/shared/utils/utils";
import type { AgentAuditStateHook } from "../hooks/useAgentAuditState";
import { findAgentInTree, formatTitle } from "../utils";
import { statusLabels } from "../workbench";
import { AgentDetailPanel } from "./AgentDetailPanel";
import { AgentTreeNodeItem } from "./AgentTreeNode";
import { Empty, ResourceView } from "./WorkbenchUI";

const statusOrder: Record<string, number> = { active: 0, running: 0, completed: 1, pending: 2, failed: 3, skipped_budget: 4 };

function SliceList({ slices, selected, onAgent }: { slices: AuditSlice[]; selected: string | null; onAgent: (id: string) => void }) {
  const { t: translate } = useTranslation();
  const linked = useRef<HTMLDetailsElement>(null);
  const skippedGroup = useRef<HTMLDetailsElement>(null);
  const { visible, skipped } = useMemo(() => {
    const sorted = [...slices].sort((a, b) => (statusOrder[a.status] ?? 4) - (statusOrder[b.status] ?? 4) || a.priority.localeCompare(b.priority));
    return { visible: sorted.filter(s => s.status !== "skipped_budget"), skipped: sorted.filter(s => s.status === "skipped_budget") };
  }, [slices]);
  const showSkipped = !visible.length || skipped.some(slice => slice.id === selected);
  useEffect(() => {
    if (showSkipped && skippedGroup.current) skippedGroup.current.open = true;
    if (linked.current) {
      linked.current.open = true;
      linked.current.scrollIntoView?.({ block: "nearest" });
    }
  }, [selected, showSkipped]);
  if (!slices.length) return <Empty>{translate("agent:noAuditSlicesYet")}</Empty>;
  function card(slice: AuditSlice) {
    const agentId = slice.assigned_agent_id;
    return <details key={slice.id} ref={slice.id === selected ? linked : undefined} className={cn("group/slice rounded-md border border-border bg-card p-2.5 text-xs",
      slice.status === "running" && "border-emerald-500/45 bg-emerald-500/5", slice.status === "failed" && "border-rose-500/40",
      slice.id === selected && "border-primary/50")}>
      <summary className="cursor-pointer list-none rounded">
        <span className="mb-1 flex items-center justify-between gap-2 font-mono text-[11px]">
          <strong className={slice.priority === "P0" ? "text-rose-700 dark:text-rose-300" : "text-amber-700 dark:text-amber-300"}>{slice.priority}</strong>
          <span className="ml-auto text-muted-foreground">{statusLabels[slice.status] ?? slice.status}</span>
          <ChevronDown className="size-3 text-muted-foreground transition-transform group-open/slice:rotate-180" />
        </span>
        <strong className="break-words">{formatTitle(slice.title || slice.slice_key)}</strong>
        <span className="mt-1 block font-mono text-[11px] text-muted-foreground">{slice.target_files.length} {translate("agent:files")} {slice.signal_ids.length} {translate("agent:signals")} {slice.findings_count} {translate("agent:findings")}</span>
      </summary>
      <div className="mt-2 space-y-1 border-t border-border pt-2 font-mono text-[11px] text-muted-foreground">
        <p className="break-all">{slice.slice_key}</p>
        {agentId && <button type="button" onClick={() => onAgent(agentId)} className="inline-flex max-w-full items-center gap-1 rounded text-primary hover:underline"><Bot className="size-3 shrink-0" />
          <span className="truncate">Agent {formatTitle(agentId)}</span><ArrowRight className="size-3 shrink-0" /></button>}
        {slice.target_files.map(path => <p key={path} className="break-all">{path}</p>)}
        {!!slice.entry_points.length && <p className="break-all">{translate("agent:entryPoints")} {slice.entry_points.join(", ")}</p>}
      </div>
    </details>;
  }
  return <div className="space-y-2">
    {visible.map(card)}
    {!!skipped.length && <details ref={skippedGroup} open={showSkipped} className="border-t border-border pt-2">
      <summary className="cursor-pointer rounded text-[11px] text-muted-foreground hover:text-foreground">{translate("agent:remaining")} {skipped.length} {translate("agent:slicesDeferredDueToQuota")}</summary>
      <div className="mt-2 space-y-2">{skipped.map(card)}</div>
    </details>}
  </div>;
}

export function AuditSidebar({ audit, agent, onAgent, tab, onTab }: {
  audit: AgentAuditStateHook; agent: string; onAgent: (id: string) => void; tab: string; onTab: (tab: string) => void;
}) {
  const { t: translate } = useTranslation();
  const [sliceId, setSliceId] = useState<string | null>(null);
  const slicesById = useMemo(() => new Map(audit.slices.data?.map(slice => [slice.id, slice])), [audit.slices.data]);
  const showSlice = audit.v2 ? (id: string) => { setSliceId(id); onTab("slices"); } : undefined;
  const node = agent ? findAgentInTree(audit.treeNodes, agent) : null;
  const title = agent ? translate("agent:agentDetails") : tab === "slices" ? translate("agent:auditSlices") : translate("agent:agentExecutionTree");
  const content = "custom-scrollbar min-h-0 min-w-0 overflow-y-auto p-3";
  const trigger = "h-6 flex-none gap-1 rounded px-1.5 py-0 text-[10px] normal-case tracking-normal";
  return <Tabs value={tab} onValueChange={onTab} className="min-h-0 flex-1 gap-0 overflow-hidden border-b border-border">
    <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-border bg-card px-3.5">
      <div className="flex min-w-0 items-center gap-1.5">
        <Bot className="size-4 shrink-0 text-violet-700 dark:text-violet-300" /><h2 className="truncate font-mono text-xs font-bold">{title}</h2>
        {!agent && <span className="rounded border border-violet-500/30 bg-violet-500/10 px-1.5 font-mono text-[10px] text-violet-700 dark:text-violet-300">
          {tab === "slices" ? audit.slices.data?.length ?? "—" : audit.tree.data?.total_agents ?? "—"}
        </span>}
      </div>
      {agent ? <button type="button" onClick={() => onAgent("")} className="inline-flex items-center gap-1 rounded px-1.5 py-1 text-xs text-primary hover:bg-primary/10"><ArrowLeft className="size-3" />{translate("agent:back")}</button>
        : audit.v2 && <TabsList aria-label={translate("agent:navigationMode")} className="h-auto shrink-0 gap-0 rounded-md bg-background p-0.5">
          <TabsTrigger value="tree" aria-label={translate("agent:agentExecutionTree")} className={trigger}><GitFork className="size-3" />{translate("agent:executionTree")}</TabsTrigger>
          <TabsTrigger value="slices" aria-label={translate("agent:auditSlices")} className={trigger}><Layers3 className="size-3" />{translate("agent:slices")}</TabsTrigger>
        </TabsList>}
    </div>
    {agent ? <div className={content}>
      <AgentDetailPanel agentId={agent} node={node} slice={node?.slice_id ? slicesById.get(node.slice_id) : undefined} onSlice={showSlice} />
    </div> : <>
      <TabsContent value="tree" aria-label={translate("agent:agentExecutionTree")} className={content}>
        <ResourceView resource={audit.tree} label={translate("agent:executionTree")}>{() => audit.treeNodes.length
          ? <ul>{audit.treeNodes.map(node => <AgentTreeNodeItem key={node.agent_id} node={node} selectedId={null} onSelect={onAgent} slices={slicesById} onSlice={showSlice} />)}</ul>
          : <Empty>{translate("agent:noAgentNodesYet")}</Empty>}</ResourceView>
      </TabsContent>
      {audit.v2 && <TabsContent value="slices" className={content}>
        <ResourceView resource={audit.slices} label={translate("agent:auditSlices")}>{slices => <SliceList slices={slices} selected={sliceId} onAgent={onAgent} />}</ResourceView>
      </TabsContent>}
    </>}
  </Tabs>;
}
