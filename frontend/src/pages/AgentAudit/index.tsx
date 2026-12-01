import { useTranslation } from "react-i18next";
import { useCallback, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { AlertTriangle, Fingerprint, ListFilter, ShieldCheck, Terminal } from "lucide-react";
import { toast } from "sonner";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cancelAgentTask, resumeAgentTask } from "@/shared/api/agentTasks";
import CreateAgentTaskDialog from "@/components/agent/CreateAgentTaskDialog";
import { AgentErrorBoundary } from "./components/AgentErrorBoundary";
import { SplashScreen } from "./components/SplashScreen";
import { Header } from "./components/Header";
import { StatsPanel } from "./components/StatsPanel";
import { FindingsPanel } from "./components/FindingsPanel";
import { AuditSidebar } from "./components/AuditSidebar";
import { LiveTrace, TraceToolbar, useTraceView } from "./components/LiveTrace";
import { SurfacePanel } from "./components/SurfacePanel";
import { SignalsPanel } from "./components/SignalsPanel";
import { ResourceView } from "./components/WorkbenchUI";
import ReportExportDialog from "./components/ReportExportDialog";
import { useAgentAuditState } from "./hooks/useAgentAuditState";
import "./workbench.css";

function Workbench({ taskId, onNew }: { taskId: string; onNew: () => void }) {
  const { t: translate } = useTranslation();
  const audit = useAgentAuditState(taskId);
  const [tab, setTab] = useState("trace");
  const [sideTab, setSideTab] = useState("tree");
  const [autoScroll, setAutoScroll] = useState(true);
  const [signalId, setSignalId] = useState<string | null>(null);
  const [agent, setAgent] = useState("");
  const [focusId, setFocusId] = useState<string | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [resuming, setResuming] = useState(false);
  const view = useTraceView(audit.trace.rows, audit.treeNodes, agent);
  const selectAgent = useCallback((id: string) => {
    setAgent(id);
    setSideTab("tree");
    if (id) setTab("trace");
  }, []);
  const selectSideTab = (key: string) => { setAgent(""); setSideTab(key); };
  const selectSignal = (id: string) => { setSignalId(id); setTab("signals"); };
  const { data: findings, refresh: refreshFindings } = audit.findings;
  const findingsById = useMemo(() => {
    const byId = new Map(findings?.map(finding => [finding.id, finding]));
    for (const finding of findings ?? []) {
      if (finding.candidate_id) byId.set(finding.candidate_id, finding);
    }
    return byId;
  }, [findings]);
  const selectFinding = useCallback((id: string) => {
    const finding = findingsById.get(id);
    if (!finding) refreshFindings();
    setFocusId(finding?.id ?? id);
    setTab("findings");
  }, [findingsById, refreshFindings]);
  async function cancel() {
    if (!audit.v2 || cancelling) return;
    setCancelling(true);
    try {
      await cancelAgentTask(taskId);
      toast.success(translate("agent:stopRequested"));
      audit.task.refresh();
    } catch { toast.error(translate("agent:couldNotStopTask")); }
    finally { setCancelling(false); }
  }
  async function resume() {
    if (!audit.v2 || audit.running || resuming) return;
    setResuming(true);
    try {
      await resumeAgentTask(taskId);
      toast.success(translate("agent:auditResumedFromTheLatestCheckpoint"));
      audit.task.refresh();
    } catch { toast.error(translate("agent:couldNotResumeFromCheckpoint")); }
    finally { setResuming(false); }
  }
  const content = "custom-scrollbar min-h-0 min-w-0 overflow-y-auto p-4 lg:p-5";
  return <div className="audit-workbench flex min-h-screen min-w-0 flex-col bg-background text-foreground lg:h-dvh lg:min-h-0 lg:overflow-hidden">
    <ResourceView resource={audit.task} label={translate("common:auditTasks")}>{task => {
      const canResume = audit.v2 && !audit.running && (
        ["failed", "cancelled", "paused"].includes(task.status) || Boolean(task.error_message) ||
        (audit.slices.data?.some(s => s.status === "failed") ?? false) ||
        (task.slices_total > 0 && task.slices_completed === 0)
      );
      const panels = [
        { key: "trace", label: translate("agent:liveTrace"), icon: Terminal },
        { key: "findings", label: translate("agent:findingsAndEvidenceChains"), icon: ShieldCheck, count: audit.findings.data?.filter(f => !audit.v2 || f.critic_verdict !== "rejected_fp").length ?? task.findings_count },
        ...(audit.v2 ? [{ key: "surface", label: translate("agent:attackSurfaceAndSharedBlackboard"), icon: Fingerprint },
          { key: "signals", label: translate("agent:sastSignalPool"), icon: ListFilter, count: audit.signals.data?.length ?? task.signals_total }] : []),
      ];
      return <>
        <Header task={task} isRunning={audit.running} isCancelling={cancelling} onCancel={cancel}
          canResume={canResume} isResuming={resuming} onResume={resume} onExport={() => setExportOpen(true)} onNewAudit={onNew} />
        {task.error_message && <div role="alert" className="flex shrink-0 items-center gap-2 border-b border-destructive/30 bg-destructive/5 px-4 py-1.5 text-xs text-destructive">
          <AlertTriangle className="size-3.5 shrink-0" /><span className="max-h-20 overflow-auto break-words">{task.error_message}</span>
        </div>}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col lg:flex-row lg:overflow-hidden">
          <Tabs value={tab} onValueChange={key => { setTab(key); setFocusId(null); setSignalId(null); }}
            className="audit-main min-h-0 min-w-0 flex-1 gap-0 border-border lg:overflow-hidden lg:border-r">
            <div className="audit-toolbar flex shrink-0 items-center justify-between gap-x-2 border-b border-border bg-card px-4">
              <div className="audit-tab-strip custom-scrollbar min-w-0 overflow-x-auto py-1">
                <TabsList aria-label={translate("agent:auditWorkbench")} className="h-auto min-w-max gap-0.5 rounded-lg bg-background p-0.5">
                  {panels.map(({ key, label, icon: Icon, count }) => <TabsTrigger key={key} value={key} aria-label={label}
                    className="h-7 flex-none gap-1 rounded-md px-1.5 py-0 text-[11px] tracking-normal data-[state=active]:bg-primary/10 data-[state=active]:text-primary">
                    <Icon className="audit-tab-icon size-3.5" />{label}
                    {count != null && <span className={key === "findings" ? "rounded bg-rose-500/15 px-1 text-rose-700 dark:text-rose-300" : "rounded bg-muted px-1 text-muted-foreground"}>{count}</span>}
                  </TabsTrigger>)}
                </TabsList>
              </div>
              <TraceToolbar connection={audit.trace.connection} view={view} active={tab === "trace"} agent={agent} onAgent={selectAgent}
                autoScroll={autoScroll} onAutoScroll={() => setAutoScroll(!autoScroll)} />
            </div>
            <TabsContent value="trace" className="min-h-0 min-w-0 data-[state=active]:flex data-[state=active]:flex-col">
              <LiveTrace key={agent} trace={audit.trace} view={view} findingsById={findingsById} task={task} running={audit.running} agent={agent} onAgent={selectAgent}
                onFinding={selectFinding} autoScroll={autoScroll} onPause={() => setAutoScroll(false)} />
            </TabsContent>
            <TabsContent value="findings" className={content}>
              <ResourceView resource={audit.findings} label={translate("agent:vulnerabilityFindings")}>{findings => <FindingsPanel key={focusId} findings={findings} legacy={!audit.v2} focusId={focusId} refresh={audit.findings.refresh} />}</ResourceView>
            </TabsContent>
            {audit.v2 && <>
              <TabsContent value="surface" className={content}>
                <ResourceView resource={audit.blackboard} label={translate("agent:sharedBlackboard")}>{notes => <SurfacePanel task={task} notes={notes} signals={audit.signals.data} onSignal={selectSignal} />}</ResourceView>
              </TabsContent>
              <TabsContent value="signals" className={content}>
                <ResourceView resource={audit.signals} label={translate("agent:sastSignals")}>{signals => <SignalsPanel key={signalId} signals={signals} focusId={signalId} onFinding={selectFinding} />}</ResourceView>
              </TabsContent>
            </>}
          </Tabs>
          <aside aria-label={translate("agent:auditNavigation")} className="flex min-h-0 w-full shrink-0 flex-col border-t border-border bg-background lg:w-[320px] lg:border-t-0 xl:w-[360px]">
            <AuditSidebar audit={audit} agent={agent} onAgent={selectAgent} tab={sideTab} onTab={selectSideTab} />
            <StatsPanel task={task} findings={audit.findings.data} onFindings={() => { setFocusId(null); setTab("findings"); }} />
          </aside>
        </div>
        {exportOpen && <ReportExportDialog open={exportOpen} onOpenChange={setExportOpen} task={task} findings={audit.findings.data ?? []} />}
      </>;
    }}</ResourceView>
  </div>;
}

export default function AgentAuditPage() {
  const { taskId } = useParams<{ taskId: string }>();
  const [creating, setCreating] = useState(false);
  const openCreate = () => setCreating(true);
  return <AgentErrorBoundary key={taskId} taskId={taskId} onRetry={() => window.location.reload()}>
    {taskId ? <Workbench taskId={taskId} onNew={openCreate} /> : <SplashScreen onComplete={openCreate} />}
    {creating && <CreateAgentTaskDialog open={creating} onOpenChange={setCreating} />}
  </AgentErrorBoundary>;
}
