import { lazy, type ReactNode } from "react";
import { routeMetadata } from "./navigation";

export interface RouteConfig {
  titleKey: string;
  path: string;
  element: ReactNode;
  visible?: boolean;
  adminOnly?: boolean;
}

const pages = {
  Dashboard: lazy(() => import("@/pages/Dashboard")),
  Projects: lazy(() => import("@/pages/Projects")),
  ProjectDetail: lazy(() => import("@/pages/ProjectDetail")),
  RecycleBin: lazy(() => import("@/pages/RecycleBin")),
  InstantAnalysis: lazy(() => import("@/pages/InstantAnalysis")),
  AuditTasks: lazy(() => import("@/pages/AuditTasks")),
  TaskDetail: lazy(() => import("@/pages/TaskDetail")),
  AgentAudit: lazy(() => import("@/pages/AgentAudit")),
  AdminDashboard: lazy(() => import("@/pages/AdminDashboard")),
  Settings: lazy(() => import("@/pages/Settings")),
  Account: lazy(() => import("@/pages/Account")),
  AuditRules: lazy(() => import("@/pages/AuditRules")),
  PromptManager: lazy(() => import("@/pages/PromptManager")),
};

const routes: RouteConfig[] = routeMetadata.map(({ page, ...route }) => {
  const Page = pages[page];
  return { ...route, element: <Page /> };
});

export default routes;
