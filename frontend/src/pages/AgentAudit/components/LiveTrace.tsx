import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, Brain, Radio, Wrench } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { AgentTreeNode } from "@/shared/api/agentTasks";
import type { AgentAuditStateHook, TraceConnection } from "../hooks/useAgentAuditState";
import { traceLabels, type TraceRow } from "../trace";
import { Empty, FilterSelect, Tag } from "./WorkbenchUI";
import { statusLabels } from "../workbench";

const connections: Record<TraceConnection, string> = {
  loading: "加载执行记录", connecting: "正在连接", live: "实时连接", history: "历史回放", retrying: "正在重连", error: "加载失败",
};

function TraceItem({ row, name }: { row: TraceRow; name?: string }) {
  const time = row.timestamp && new Date(row.timestamp);
  return <li className="space-y-1.5 border-b border-border py-3 last:border-0">
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      {time && Number.isFinite(time.getTime()) && <time dateTime={row.timestamp} className="font-mono tabular-nums">{time.toLocaleTimeString("zh-CN", { hour12: false })}</time>}
      {name && <span className="break-all">{name}</span>}
    </div>
    {row.kind === "reasoning" && <details>
      <summary className="w-fit cursor-pointer rounded text-sm font-medium"><Brain className="mr-1 inline size-4 text-violet-600 dark:text-violet-300" />{row.eventType === "thinking_delta" ? "Agent 输出" : "推理记录"}</summary>
      <p className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-muted/50 p-3 text-sm leading-relaxed">{row.text || "等待内容…"}</p>
    </details>}
    {row.kind === "tools" && <div className="space-y-2">
      <p className="flex items-center gap-2 text-sm font-medium"><Wrench size={15} />{(row.count ?? row.calls.length) > 1 ? "并行工具调用" : "工具调用"} <Tag>{row.count ?? row.calls.length}</Tag></p>
      {row.calls.map((call, i) => <details key={call.id || i} className="rounded-md border border-border bg-background p-2 text-xs">
        <summary className="cursor-pointer rounded"><strong className="break-all font-mono">{call.name}</strong>
          <span className="ml-2 text-muted-foreground">{statusLabels[call.status]}{call.duration != null && ` / ${call.duration} ms`}</span>
        </summary>
        {(call.input || call.output) ? <div className="mt-2 space-y-1.5">
          {call.input && <pre className="whitespace-pre-wrap break-all"><span className="text-muted-foreground">输入 </span>{call.input}</pre>}
          {call.output && <pre className="whitespace-pre-wrap break-all"><span className="text-muted-foreground">结果 </span>{call.output}</pre>}
        </div> : <p className="mt-2 text-muted-foreground">暂无调用预览</p>}
      </details>)}
    </div>}
    {row.kind === "event" && <div className="space-y-1">
      <p className="flex flex-wrap items-baseline gap-x-2 text-sm"><strong className="break-all font-medium">{traceLabels[row.eventType] || row.eventType}</strong>
        {row.text && <span className="whitespace-pre-wrap break-words text-muted-foreground">{row.text}</span>}</p>
      {row.detail && <details><summary className="w-fit cursor-pointer rounded text-xs text-primary">事件详情</summary><pre className="mt-1 whitespace-pre-wrap break-all text-xs">{row.detail}</pre></details>}
    </div>}
  </li>;
}

export function LiveTrace({ trace, tree, agent, setAgent }: {
  trace: AgentAuditStateHook["trace"]; tree: AgentTreeNode[]; agent: string; setAgent: (id: string) => void;
}) {
  const [autoScroll, setAutoScroll] = useState(true);
  const [limit, setLimit] = useState(120);
  const viewport = useRef<HTMLDivElement>(null);
  const names = useMemo(() => {
    const map = new Map<string, string>();
    function visit(nodes: AgentTreeNode[]) {
      for (const node of nodes) { map.set(node.agent_id, node.agent_name); visit(node.children ?? []); }
    }
    visit(tree);
    return map;
  }, [tree]);
  // Older events identify agents by name. Keep exact matches so sibling hunters never share a filter.
  const options = useMemo(() => {
    const entries = new Map(names);
    const knownNames = new Set(names.values());
    for (const row of trace.rows) {
      if (row.agent && !entries.has(row.agent) && !knownNames.has(row.agent)) entries.set(row.agent, row.agent);
    }
    if (agent && !entries.has(agent)) entries.set(agent, agent);
    return entries;
  }, [agent, names, trace.rows]);
  const filtered = useMemo(() => agent ? trace.rows.filter(row => row.agent === agent || row.agent === names.get(agent)) : trace.rows, [agent, names, trace.rows]);
  useEffect(() => {
    if (autoScroll && viewport.current) viewport.current.scrollTop = viewport.current.scrollHeight;
  }, [autoScroll, filtered]);

  return <section className="space-y-2">
    <div className="flex flex-wrap items-center gap-2">
      <FilterSelect aria-label="按 Agent 筛选" value={agent} onChange={e => { setAgent(e.target.value); setLimit(120); }}>
        <option value="">全部 Agent</option>
        {Array.from(options, ([id, label]) => <option key={id} value={id}>{label}</option>)}
      </FilterSelect>
      <Button variant={autoScroll ? "outline" : "ghost"} size="sm" aria-pressed={autoScroll} onClick={() => setAutoScroll(!autoScroll)}><ArrowDown />自动滚动</Button>
      <span role="status" className="ml-auto inline-flex items-center gap-1.5 text-xs text-muted-foreground"><Radio size={14} />{connections[trace.connection]}</span>
    </div>
    {trace.error && <div role="alert" className="flex items-center justify-between gap-2 text-sm"><span>{trace.error}</span><Button size="sm" variant="outline" onClick={trace.retry}>重试</Button></div>}
    <div ref={viewport} tabIndex={0} aria-label="执行流记录" className="max-h-[60vh] overflow-auto overscroll-contain rounded-lg border border-border px-3">
      {filtered.length > limit && <Button className="mt-2" variant="ghost" size="sm" onClick={() => { setAutoScroll(false); setLimit(limit + 120); }}>加载更早的记录</Button>}
      {filtered.length ? <ol>{filtered.slice(-limit).map(row => <TraceItem key={row.key} row={row} name={names.get(row.agent) || row.agent} />)}</ol>
        : <div className="py-3"><Empty>{trace.connection === "loading" ? "正在加载执行记录…" : "暂无匹配的执行记录"}</Empty></div>}
    </div>
  </section>;
}
