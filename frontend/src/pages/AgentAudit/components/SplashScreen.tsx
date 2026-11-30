import { useEffect, useState } from "react";
import { ArrowRight, ClipboardList, Plus, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { getAgentTasks, type AgentTask } from "@/shared/api/agentTasks";
import { ResourceView, Tag } from "./WorkbenchUI";
import { isV2Task, statusLabels } from "../workbench";

export function SplashScreen({ onComplete }: { onComplete: () => void }) {
  const [tasks, setTasks] = useState<AgentTask[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    setError(null);
    getAgentTasks({ limit: 8 }).then(data => { if (active) setTasks(data); })
      .catch(err => { if (active) setError(err instanceof Error ? err.message : "请求失败"); });
    return () => { active = false; };
  }, [attempt]);

  return <div className="audit-workbench min-h-screen bg-background px-4 py-16 text-foreground sm:px-8 md:py-10">
    <div className="mx-auto max-w-5xl space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="flex items-center gap-3 text-2xl font-semibold tracking-tight"><ShieldCheck className="size-7 text-primary" />白盒安全审计</h1>
        <Button onClick={onComplete}><Plus />新建审计</Button>
      </header>
      <section className="rounded-xl border border-border bg-card">
        <div className="flex items-center justify-between border-b border-border p-4">
          <h2 className="flex items-center gap-2 text-base font-semibold"><ClipboardList size={17} />最近的审计</h2>
          <Link className="rounded text-sm text-primary hover:underline" to="/audit-tasks">全部任务</Link>
        </div>
        <ResourceView resource={{ data: tasks, error, refresh: () => setAttempt(value => value + 1) }} label="任务列表">{items => items.length
          ? <ul className="divide-y divide-border">{items.map(task => <li key={task.id}><Link to={`/agent-audit/${task.id}`} className="flex items-center gap-3 rounded-md px-4 py-3 transition-colors hover:bg-muted/50">
            <div className="min-w-0 flex-1"><strong className="block truncate text-sm font-medium">{task.name || task.id}</strong>
              <span className="text-xs text-muted-foreground">{new Date(task.created_at).toLocaleString("zh-CN")}</span></div>
            {!isV2Task(task) && <Tag>历史 v1 记录 (只读)</Tag>}<Tag>{statusLabels[task.status] ?? task.status}</Tag><ArrowRight size={15} />
          </Link></li>)}</ul>
          : <p className="px-4 py-8 text-center text-sm text-muted-foreground">暂无审计任务</p>}</ResourceView>
      </section>
    </div>
  </div>;
}
