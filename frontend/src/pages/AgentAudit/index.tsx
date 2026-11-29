import { useState } from "react";
import { useParams } from "react-router-dom";
import { Fingerprint, ListFilter, Route, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cancelAgentTask } from "@/shared/api/agentTasks";
import CreateAgentTaskDialog from "@/components/agent/CreateAgentTaskDialog";
import { AgentErrorBoundary } from "./components/AgentErrorBoundary";
import { SplashScreen } from "./components/SplashScreen";
import { Header } from "./components/Header";
import { StatsPanel } from "./components/StatsPanel";
import { FindingsPanel } from "./components/FindingsPanel";
import { AuditSidebar } from "./components/AuditSidebar";
import { LiveTrace } from "./components/LiveTrace";
import { SurfacePanel } from "./components/SurfacePanel";
import { SignalsPanel } from "./components/SignalsPanel";
import { ResourceView } from "./components/WorkbenchUI";
import ReportExportDialog from "./components/ReportExportDialog";
import { useAgentAuditState } from "./hooks/useAgentAuditState";
import "./workbench.css";

function Workbench({ taskId, onNew }: { taskId: string; onNew: () => void }) {
  const audit = useAgentAuditState(taskId);
  const [tab, setTab] = useState("findings");
  const [agent, setAgent] = useState("");
  const [focusId, setFocusId] = useState<string | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const selectAgent = (id: string) => { setAgent(id); setTab("trace"); };
  const selectFinding = (id: string) => {
    if (audit.findings.data && !audit.findings.data.some(item => item.id === id)) { toast.error("关联发现尚未载入"); audit.findings.refresh(); }
    setFocusId(id);
    setTab("findings");
  };
  async function cancel() {
    if (!audit.v2 || cancelling) return;
    setCancelling(true);
    try {
      await cancelAgentTask(taskId);
      toast.success("已请求停止任务");
      audit.task.refresh();
    } catch { toast.error("停止任务失败"); }
    finally { setCancelling(false); }
  }
  const panels = [
    { key: "findings", label: "漏洞与证据链", icon: ShieldCheck },
    ...(audit.v2 ? [{ key: "surface", label: "攻击面与安全黑板", icon: Fingerprint }, { key: "signals", label: "SAST 信号消化池", icon: ListFilter }] : []),
    { key: "trace", label: "实时执行流", icon: Route },
  ];
  return <div className="audit-workbench min-h-screen bg-background px-3 pb-8 pt-14 text-foreground md:px-5 md:pt-6 xl:px-8">
    <div className="mx-auto max-w-[104rem] space-y-5">
      <ResourceView resource={audit.task} label="审计任务">{task => <>
        <Header task={task} isRunning={audit.running} isCancelling={cancelling} onCancel={cancel} onExport={() => setExportOpen(true)} onNewAudit={onNew} />
        {task.error_message && <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm">{task.error_message}</p>}
        <StatsPanel task={task} findings={audit.findings.data} />
        <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[13.5rem_minmax(0,1fr)] 2xl:grid-cols-[17rem_minmax(0,1fr)]">
          <AuditSidebar audit={audit} agent={agent} onAgent={selectAgent} />
          <Tabs value={tab} onValueChange={setTab} className="min-w-0 gap-0 rounded-xl border border-border bg-card">
            <div className="overflow-x-auto border-b border-border px-3">
              <TabsList aria-label="审计工作区" className="h-auto min-w-max gap-1 rounded-none border-0 bg-transparent p-0">
                {panels.map(({ key, label, icon: Icon }) => <TabsTrigger key={key} value={key} className="h-12 rounded-none border-0 border-b-2 border-transparent px-2 text-sm font-medium normal-case tracking-normal data-[state=active]:border-primary data-[state=active]:bg-transparent data-[state=active]:shadow-none">
                  <Icon className="size-4" />{label}
                </TabsTrigger>)}
              </TabsList>
            </div>
            <TabsContent value="findings" className="min-w-0 p-3 md:p-4">
              <ResourceView resource={audit.findings} label="漏洞发现">{findings => <FindingsPanel key={focusId} findings={findings} legacy={!audit.v2} focusId={focusId} refresh={audit.findings.refresh} />}</ResourceView>
            </TabsContent>
            {audit.v2 && <>
              <TabsContent value="surface" className="min-w-0 p-3 md:p-4">
                <ResourceView resource={audit.blackboard} label="安全黑板">{notes => <SurfacePanel task={task} notes={notes} signals={audit.signals.data} />}</ResourceView>
              </TabsContent>
              <TabsContent value="signals" className="min-w-0 p-3 md:p-4">
                <ResourceView resource={audit.signals} label="SAST 信号">{signals => <SignalsPanel signals={signals} onFinding={selectFinding} />}</ResourceView>
              </TabsContent>
            </>}
            <TabsContent value="trace" className="min-w-0 p-3 md:p-4">
              <LiveTrace trace={audit.trace} tree={audit.treeNodes} agent={agent} setAgent={setAgent} />
            </TabsContent>
          </Tabs>
        </div>
        {exportOpen && <ReportExportDialog open={exportOpen} onOpenChange={setExportOpen} task={task} findings={audit.findings.data ?? []} />}
      </>}</ResourceView>
    </div>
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
