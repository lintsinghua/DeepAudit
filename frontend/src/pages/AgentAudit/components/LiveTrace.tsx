import { useTranslation } from "react-i18next";
import i18n from "@/i18n";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { ArrowDown, Download, Filter, Loader2, X } from "lucide-react";
import { toast } from "sonner";
import { TabsContent } from "@/components/ui/tabs";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { exportAgentEvents, type AgentFinding, type AgentTask, type AgentTreeNode } from "@/shared/api/agentTasks";
import { cn, downloadBlob } from "@/shared/utils/utils";
import type { AgentAuditStateHook, TraceConnection } from "../hooks/useAgentAuditState";
import type { TracePosition, TraceState } from "../trace";
import { formatTitle } from "../utils";
import { auditTokens, isV2Task, statusLabels } from "../workbench";
import { LogEntry } from "./LogEntry";
import { Empty, FilterSelect } from "./WorkbenchUI";

const connections: Record<TraceConnection, string> = {
  get loading() { return i18n.t("agent:loadingExecutionTrace"); },
  get connecting() { return i18n.t("agent:connecting"); },
  get live() { return i18n.t("agent:connected"); },
  get history() { return i18n.t("agent:historyReplay"); },
  get retrying() { return i18n.t("agent:reconnecting"); },
  get error() { return i18n.t("agent:couldNotLoad"); },
};

const noPositions: TracePosition[] = [];
const noTree: AgentTreeNode[] = [];
const VISIBLE_PAGE_SIZE = 120;

function useTraceView(positions: TracePosition[], tree: AgentTreeNode[], agent: string) {
  const { names, idsByName, runningNames } = useMemo(() => {
    const names = new Map<string, string>();
    const idsByName = new Map<string, string>();
    const runningNames: string[] = [];
    function visit(nodes: AgentTreeNode[]) {
      for (const node of nodes) {
        const name = formatTitle(node.agent_name) || node.agent_id;
        names.set(node.agent_id, name);
        // Only resolve a v1 name to a tree ID when that name identifies one agent.
        idsByName.set(node.agent_name, idsByName.has(node.agent_name) ? "" : node.agent_id);
        if (node.status === "running") runningNames.push(name);
        visit(node.children ?? []);
      }
    }
    visit(tree);
    return { names, idsByName, runningNames };
  }, [tree]);
  const resolveAgent = useCallback((id: string) => names.has(id) ? id : idsByName.get(id) || id, [names, idsByName]);
  const agents = useMemo(() => {
    const agents = new Map(names);
    for (const position of positions) {
      const agentId = resolveAgent(position.agent);
      if (agentId && !agents.has(agentId)) agents.set(agentId, formatTitle(agentId));
    }
    return agents;
  }, [positions, names, resolveAgent]);
  const entries = useMemo(() => agent ? positions.filter(p => resolveAgent(p.agent) === agent) : positions, [positions, agent, resolveAgent]);
  return { entries, agents, runningNames, resolveAgent };
}

type TraceView = ReturnType<typeof useTraceView>;

function TraceToolbar({ taskId, connection, view, total, active, agent, onAgent, autoScroll, onAutoScroll }: {
  taskId: string; connection: TraceConnection; view: TraceView; total: number; active: boolean;
  agent: string; onAgent: (id: string) => void; autoScroll: boolean; onAutoScroll: () => void;
}) {
  const { t: translate } = useTranslation();
  const [exporting, setExporting] = useState(false);
  async function download(format: "json" | "markdown") {
    setExporting(true);
    try {
      const blob = await exportAgentEvents(taskId, format, agent || undefined);
      downloadBlob(blob, `deepaudit-activity-log-${taskId.slice(0, 8)}.${format === "json" ? "json" : "md"}`);
    } catch {
      toast.error(translate("agent:couldNotExportLog"));
    } finally {
      setExporting(false);
    }
  }
  return <div className="audit-trace-controls flex min-w-0 items-center gap-2 whitespace-nowrap font-mono text-[11px]">
    <span role="status" className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-full border border-border bg-background px-2 py-0.5 text-muted-foreground",
      connection === "live" && "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
      (connection === "retrying" || connection === "error") && "border-amber-500/30 text-amber-700 dark:text-amber-300")}>
      <span aria-hidden="true" className="size-1.5 rounded-full bg-current" />{connections[connection]}
    </span>
    <span className="rounded border border-border bg-background px-1.5 py-0.5 tabular-nums text-muted-foreground">{agent && active ? `${view.entries.length} / ` : ""}{total} {translate("agent:records")}</span>
    {active && <>
      <FilterSelect aria-label={translate("agent:filterByAgent")} value={agent} onChange={e => onAgent(e.target.value)} className="ml-auto h-7 w-28 max-w-[9rem] shrink overflow-hidden text-ellipsis px-1.5 text-[11px]">
        <option value="">{translate("agent:allAgents")}</option>
        {Array.from(view.agents, ([id, name]) => <option key={id} value={id}>{name}</option>)}
        {agent && !view.agents.has(agent) && <option value={agent}>{formatTitle(agent)}</option>}
      </FilterSelect>
      <button type="button" aria-pressed={autoScroll} onClick={onAutoScroll} title={translate("agent:autoScroll")} aria-label={translate("agent:autoScroll")}
        className={cn("inline-flex h-7 shrink-0 items-center gap-1 rounded border border-border px-1.5 text-muted-foreground transition-colors",
          autoScroll && "border-primary/40 bg-primary/10 text-primary")}>
        <ArrowDown className="size-3" /><span className="audit-auto-label">{translate("agent:autoScroll")}</span>
      </button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild disabled={exporting}>
          <Button type="button" variant="outline" size="sm" aria-label={translate("agent:exportLog")} aria-busy={exporting}
            title={translate("agent:exportLog")} className="h-7 shrink-0 gap-1 px-1.5 text-[11px] font-normal [&_svg]:size-3.5">
            {exporting ? <Loader2 className="motion-safe:animate-spin" /> : <Download />}
            <span className="audit-export-label">{translate("agent:exportLog")}</span>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-28">
          <DropdownMenuItem className="px-2 py-1.5 text-xs" onSelect={() => download("json")}>JSON</DropdownMenuItem>
          <DropdownMenuItem className="px-2 py-1.5 text-xs" onSelect={() => download("markdown")}>Markdown</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </>}
  </div>;
}

interface TraceProps {
  trace: AgentAuditStateHook["trace"]; task: AgentTask; running: boolean;
  findingsById: ReadonlyMap<string, AgentFinding>;
  agent: string; onAgent: (id: string) => void; onFinding: (id: string) => void;
}

export function TraceSection({ active, tree, children, ...props }: TraceProps & {
  active: boolean; tree: AgentTreeNode[]; children: ReactNode;
}) {
  const [autoScroll, setAutoScroll] = useState(true);
  const { journal } = props.trace;
  // While another tab is open only a change in the toolbar's record count needs a render.
  const snapshot = useSyncExternalStore<TraceState | number>(journal.subscribe, () =>
    active ? journal.getSnapshot() : journal.getSnapshot().positions.length);
  const state = typeof snapshot === "number" ? null : snapshot;
  const view = useTraceView(state?.positions ?? noPositions, active ? tree : noTree, props.agent);
  return <>
    <div className="audit-toolbar flex shrink-0 items-center justify-between gap-x-2 border-b border-border bg-card px-4">
      {children}
      <TraceToolbar taskId={props.task.id} connection={props.trace.connection} view={view} total={typeof snapshot === "number" ? snapshot : snapshot.positions.length}
        active={active} agent={props.agent} onAgent={props.onAgent} autoScroll={autoScroll} onAutoScroll={() => setAutoScroll(value => !value)} />
    </div>
    <TabsContent value="trace" className="min-h-0 min-w-0 data-[state=active]:flex data-[state=active]:flex-col">
      {state && <LiveTrace key={props.agent} {...props} state={state} view={view} autoScroll={autoScroll} onPause={() => setAutoScroll(false)} />}
    </TabsContent>
  </>;
}

function LiveTrace({ trace, state, view, findingsById, task, running, agent, onAgent, onFinding, autoScroll, onPause }: TraceProps & {
  state: TraceState; view: TraceView; autoScroll: boolean; onPause: () => void;
}) {
  const { t: translate } = useTranslation();
  const [limit, setLimit] = useState(VISIBLE_PAGE_SIZE);
  const [historyOrder, setHistoryOrder] = useState<number | null>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const { entries, agents, runningNames } = view;
  useEffect(() => {
    if (autoScroll) setHistoryOrder(null);
    if (autoScroll && viewport.current) viewport.current.scrollTop = viewport.current.scrollHeight;
  }, [autoScroll, entries, state.rows]);
  const start = historyOrder === null || autoScroll ? Math.max(0, entries.length - limit)
    : Math.max(0, entries.findIndex(position => position.order >= historyOrder));
  async function loadEarlier() {
    onPause();
    if (await trace.loadEarlier()) {
      // Open the fetched page without mounting every intervening card.
      setHistoryOrder(trace.journal.getSnapshot().positions[0]?.order ?? null);
      setLimit(VISIBLE_PAGE_SIZE);
      if (viewport.current) viewport.current.scrollTop = 0;
    }
  }
  const action = running ? runningNames.join(", ") || task.current_step || task.current_phase : statusLabels[task.status] ?? task.status;

  return <>
    {agent && <div className="flex shrink-0 items-center justify-between gap-2 border-b border-primary/25 bg-primary/10 px-4 py-1.5 font-mono text-xs text-primary">
      <span className="flex min-w-0 items-center gap-2"><Filter className="size-3.5 shrink-0" /><span className="truncate">{agents.get(agent) || formatTitle(agent)}</span></span>
      <button type="button" onClick={() => onAgent("")} className="inline-flex shrink-0 items-center gap-1 rounded px-1.5 hover:bg-primary/10"><X className="size-3" />{translate("agent:clearFilters")}</button>
    </div>}
    {trace.error && <div role="alert" className="flex items-center justify-between gap-2 px-4 py-2 text-xs text-destructive">
      <span>{trace.error}</span><Button size="sm" variant="outline" onClick={trace.retry}>{translate("common:retry")}</Button>
    </div>}
    <div ref={viewport} tabIndex={0} aria-label={translate("agent:executionTrace")} className="custom-scrollbar max-h-[65svh] min-h-0 flex-1 overflow-y-auto bg-muted/20 p-4 lg:max-h-none lg:p-5">
      {trace.earlierError && <p role="alert" className="mb-2 text-xs text-destructive">{trace.earlierError}</p>}
      {trace.hasEarlierHistory && <Button className="mb-2 mr-2" variant="outline" size="sm" disabled={trace.loadingEarlier} onClick={loadEarlier}>
        {translate(trace.loadingEarlier ? "common:loading" : "agent:loadEarlierServerLogs")}
      </Button>}
      {start > 0 && <Button className="mb-2" variant="outline" size="sm" onClick={() => {
        onPause();
        const count = Math.min(start, VISIBLE_PAGE_SIZE);
        setHistoryOrder(entries[start - count].order);
        setLimit(limit + count);
      }}>{translate("agent:loadEarlierRecords")}</Button>}
      {entries.length ? <ol className="space-y-2.5">{entries.slice(start, start + limit).map(position => {
        const row = state.rows[position.row - state.firstRow];
        const agentId = view.resolveAgent(position.agent);
        const call = position.call !== undefined && row.kind === "tools" ? row.calls[position.call - (row.firstCall ?? 0)] : undefined;
        return <LogEntry key={position.call === undefined ? row.key : `${row.key}/call-${position.call}`} row={row} call={call}
          agentId={agentId} agentName={agents.get(agentId) || ""} onAgent={onAgent} onFinding={onFinding}
          finding={row.kind === "event" && row.findingId ? findingsById.get(row.findingId) : undefined} />;
      })}</ol>
        : <Empty>{trace.connection === "loading" ? translate("agent:loadingTraceProgress") : translate("agent:noMatchingTraceRecords")}</Empty>}
      {start + limit < entries.length && <Button className="mt-2" variant="outline" size="sm" onClick={() => setLimit(limit + VISIBLE_PAGE_SIZE)}>
        {translate("agent:showLaterRecords")}
      </Button>}
    </div>
    <footer className="relative flex h-10 shrink-0 items-center justify-between gap-2 overflow-hidden border-t border-border bg-card px-4 font-mono text-[11px]">
      <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 left-0 bg-primary/10 motion-safe:transition-[width]" style={{ width: `${task.progress_percentage}%` }} />
      <span className="relative flex min-w-0 items-center gap-2">
        {running ? <Loader2 className="size-3.5 shrink-0 text-primary motion-safe:animate-spin" /> : <span className="size-1.5 shrink-0 rounded-full bg-muted-foreground" />}
        <span className="truncate" title={formatTitle(action || "")}>{formatTitle(action || "")}</span>
      </span>
      <span className="relative flex shrink-0 items-center gap-2 tabular-nums text-muted-foreground">
        {isV2Task(task) ? <span>{translate("agent:slices")} {task.slices_completed}/{task.slices_total}</span> : <span>{translate("common:files")} {task.analyzed_files}/{task.total_files}</span>}
        <span className="border-l border-border pl-2">{translate("agent:tools")} {task.tool_calls_count}</span>
        <span className="border-l border-border pl-2">Token {auditTokens(task).toLocaleString()}</span>
      </span>
    </footer>
  </>;
}
