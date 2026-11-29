import { useEffect, useMemo, useRef, useState } from "react";
import { GitFork, Layers3 } from "lucide-react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { AuditSlice } from "@/shared/api/agentTasks";
import type { AgentAuditStateHook } from "../hooks/useAgentAuditState";
import { statusLabels } from "../workbench";
import { AgentTreeNodeItem } from "./AgentTreeNode";
import { Empty, ResourceView, Tag } from "./WorkbenchUI";

function SliceList({ slices, selected }: { slices: AuditSlice[]; selected: string | null }) {
  const linked = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (linked.current) {
      linked.current.open = true;
      linked.current.scrollIntoView?.({ block: "nearest" });
    }
  }, [selected]);
  const priorities = [...new Set(slices.map(slice => slice.priority))].sort();
  if (!slices.length) return <Empty>尚无审计切片</Empty>;
  return <div className="space-y-4">{priorities.map(priority => <section key={priority}>
    <h3 className="mb-1.5 flex items-center gap-2 font-mono text-xs font-semibold">{priority}</h3>
    <div className="space-y-1.5">{slices.filter(slice => slice.priority === priority).map(slice =>
      <details key={slice.id} ref={slice.id === selected ? linked : undefined} className="rounded-md border border-border p-2">
        <summary className="cursor-pointer rounded text-xs leading-5">
          <strong className="break-words text-sm font-medium">{slice.title}</strong>
          <span className="mt-1 flex flex-wrap items-center gap-2 text-muted-foreground">
            <Tag>{statusLabels[slice.status] ?? slice.status}</Tag>{slice.target_files.length} 文件 / {slice.findings_count} 发现
          </span>
        </summary>
        <div className="mt-2 space-y-1 border-t border-border pt-2 text-xs text-muted-foreground">
          <p className="break-all font-mono">{slice.slice_key}</p>
          {slice.assigned_agent_id && <p className="break-all">Agent {slice.assigned_agent_id}</p>}
          {slice.target_files.map(path => <p key={path} className="break-all font-mono">{path}</p>)}
          {!!slice.entry_points.length && <p className="break-all">入口 {slice.entry_points.join(", ")}</p>}
        </div>
      </details>)}</div>
  </section>)}</div>;
}

export function AuditSidebar({ audit, agent, onAgent }: { audit: AgentAuditStateHook; agent: string; onAgent: (id: string) => void }) {
  const [tab, setTab] = useState("tree");
  const [sliceId, setSliceId] = useState<string | null>(null);
  const slicesById = useMemo(() => new Map(audit.slices.data?.map(slice => [slice.id, slice])), [audit.slices.data]);
  const showSlice = (id: string) => { setSliceId(id); setTab("slices"); };
  return <aside aria-label="审计导航" className="min-w-0 self-start rounded-xl border border-border bg-card p-3">
    <Tabs value={tab} onValueChange={setTab}>
      <TabsList aria-label="导航模式" className="h-auto w-full justify-start gap-1 rounded-lg p-1">
        <TabsTrigger value="tree" className="h-8 px-2 text-xs tracking-normal"><GitFork size={14} />Agent 执行树</TabsTrigger>
        {audit.v2 && <TabsTrigger value="slices" className="h-8 px-2 text-xs tracking-normal"><Layers3 size={14} />审计切片</TabsTrigger>}
      </TabsList>
      <TabsContent value="tree" className="max-h-[62vh] overflow-auto p-1">
        <ResourceView resource={audit.tree} label="执行树">{() => audit.treeNodes.length
          ? <ul>{audit.treeNodes.map(node => <AgentTreeNodeItem key={node.agent_id} node={node} selectedId={agent || null} onSelect={onAgent} slices={slicesById} onSlice={showSlice} />)}</ul>
          : <Empty>暂无 Agent 节点</Empty>}</ResourceView>
      </TabsContent>
      {audit.v2 && <TabsContent value="slices" className="max-h-[62vh] overflow-auto p-1">
        <ResourceView resource={audit.slices} label="审计切片">{slices => <SliceList slices={slices} selected={sliceId} />}</ResourceView>
      </TabsContent>}
    </Tabs>
  </aside>;
}
