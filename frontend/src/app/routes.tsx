import Dashboard from "@/pages/Dashboard";
import Projects from "@/pages/Projects";
import ProjectDetail from "@/pages/ProjectDetail";
import RecycleBin from "@/pages/RecycleBin";
import InstantAnalysis from "@/pages/InstantAnalysis";
import AuditTasks from "@/pages/AuditTasks";
import TaskDetail from "@/pages/TaskDetail";
import AgentAudit from "@/pages/AgentAudit";
import AdminDashboard from "@/pages/AdminDashboard";
import Account from "@/pages/Account";
import AuditRules from "@/pages/AuditRules";
import PromptManager from "@/pages/PromptManager";
import type { ReactNode } from 'react';

export interface RouteConfig {
  titleKey: string;
  path: string;
  element: ReactNode;
  visible?: boolean;
}

const routes: RouteConfig[] = [
  {
    titleKey: "common:agentAudit",
    path: "/",
    element: <AgentAudit />,
    visible: true,
  },
  {
    titleKey: "common:agentAuditTask",
    path: "/agent-audit/:taskId?",
    element: <AgentAudit />,
    visible: false,
  },
  {
    titleKey: "common:dashboard",
    path: "/dashboard",
    element: <Dashboard />,
    visible: true,
  },
  {
    titleKey: "common:projects",
    path: "/projects",
    element: <Projects />,
    visible: true,
  },
  {
    titleKey: "common:projectDetails",
    path: "/projects/:id",
    element: <ProjectDetail />,
    visible: false,
  },
  {
    titleKey: "common:instantAnalysis",
    path: "/instant-analysis",
    element: <InstantAnalysis />,
    visible: true,
  },
  {
    titleKey: "common:auditTasks",
    path: "/audit-tasks",
    element: <AuditTasks />,
    visible: true,
  },
  {
    titleKey: "common:taskDetails",
    path: "/tasks/:id",
    element: <TaskDetail />,
    visible: false,
  },
  {
    titleKey: "common:auditRules",
    path: "/audit-rules",
    element: <AuditRules />,
    visible: true,
  },
  {
    titleKey: "common:promptTemplates",
    path: "/prompts",
    element: <PromptManager />,
    visible: true,
  },
  {
    titleKey: "common:systemSettings",
    path: "/admin",
    element: <AdminDashboard />,
    visible: true,
  },
  {
    titleKey: "common:recycleBin",
    path: "/recycle-bin",
    element: <RecycleBin />,
    visible: true,
  },
  {
    titleKey: "common:account",
    path: "/account",
    element: <Account />,
    visible: false, // 不在主导航显示，在侧边栏底部单独显示
  },
];

export default routes;
