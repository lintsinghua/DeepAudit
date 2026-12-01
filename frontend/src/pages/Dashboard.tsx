/**
 * Dashboard Page
 * Cyberpunk Terminal Aesthetic
 */

import { uiLocale } from "@/i18n";
import { useTranslation } from "react-i18next";
import { useAsync } from "@/shared/hooks/useAsync";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  LineChart, Line, PieChart, Pie, Cell,
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer
} from "recharts";
import {
  Activity, AlertTriangle, Clock, Code,
  FileText, GitBranch, Shield, TrendingUp, Zap,
  BarChart3, Target, ArrowUpRight, Calendar,
  MessageSquare, Bot, Cpu, Terminal
} from "lucide-react";
import { api, dbMode, isDemoMode } from "@/shared/config/database";
import type { AuditTask, UnifiedTask } from "@/shared/types";
import { Link } from "react-router-dom";
import { getRuleSets } from "@/shared/api/rules";
import { getPromptTemplates } from "@/shared/api/prompts";
import { getAgentTasks, type AgentTask } from "@/shared/api/agentTasks";

const issueTypes: Record<string, { name: string; color: string }> = {
  security: { name: "dashboard:securityIssues", color: "#f43f5e" },
  bug: { name: "dashboard:potentialBugs", color: "#f97316" },
  performance: { name: "dashboard:performanceIssues", color: "#eab308" },
  style: { name: "common:codeStyle", color: "#3b82f6" },
  maintainability: { name: "common:maintainability", color: "#8b5cf6" },
};

const tooltipClassName = "bg-popover text-popover-foreground border border-border rounded-md px-3 py-2 shadow-md font-mono text-xs";

interface IssueSlice {
  name: string;
  value: number;
  color: string;
  percentage: number;
}

interface ChartTooltipProps<T> {
  active?: boolean;
  payload?: ReadonlyArray<{ payload?: T }>;
}

function IssueDistributionEntry({ name, value, color, percentage }: IssueSlice) {
  return (
    <>
      <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
      <span className="min-w-0 flex-1 break-words">{name}</span>
      <span className="shrink-0 tabular-nums">{value.toLocaleString(uiLocale())} ({percentage}%)</span>
    </>
  );
}

function IssueDistributionTooltip({ active, payload }: ChartTooltipProps<IssueSlice>) {
  const slice = payload?.[0]?.payload;
  if (!active || !slice) return null;
  return (
    <div role="tooltip" className={`${tooltipClassName} flex items-center gap-2`}>
      <IssueDistributionEntry {...slice} />
    </div>
  );
}

function QualityTrendTooltip({ active, payload }: ChartTooltipProps<{ date: string; score: number }>) {
  const { t: translate } = useTranslation();
  const point = payload?.[0]?.payload;
  if (!active || !point) return null;
  return (
    <div role="tooltip" className={tooltipClassName}>
      <time dateTime={point.date}>{new Date(point.date).toLocaleString(uiLocale())}</time>
      <p>{translate("dashboard:qualityScore")} <span className="font-semibold">{point.score.toFixed(1)}</span></p>
    </div>
  );
}

async function loadTaskActivity() {
  const [tasks, agents] = await Promise.all([
    api.getAuditTasks().catch(() => []),
    getAgentTasks({ limit: 10 }).catch(() => []),
  ]);
  const unified: UnifiedTask[] = [
    ...(Array.isArray(tasks) ? tasks : []).map(task => ({ kind: "audit" as const, task })),
    ...(Array.isArray(agents) ? agents : []).map(task => ({ kind: "agent" as const, task })),
  ];
  const qualityTrendData = unified.flatMap(({ task }) =>
    task.completed_at && task.quality_score > 0 ? [{ date: task.completed_at, score: task.quality_score }] : []
  ).sort((a, b) => Date.parse(a.date) - Date.parse(b.date)).slice(-6);
  const recentTasks = unified.sort((a, b) => Date.parse(b.task.created_at) - Date.parse(a.task.created_at)).slice(0, 10);
  return { recentTasks, qualityTrendData };
}

export default function Dashboard() {
  const { t: translate } = useTranslation();
  const { data: stats, loading: loadingStats } = useAsync(api.getProjectStats);
  const { data: projects, loading: loadingProjects } = useAsync(api.getProjects);
  const { data: activity, loading: loadingActivity } = useAsync(loadTaskActivity);
  const { data: distribution, loading: loadingDistribution } = useAsync(api.getTaskStats);
  const { data: ruleStats, loading: loadingRules } = useAsync(async () => {
    const { items } = await getRuleSets();
    return {
      total: items.reduce((sum, item) => sum + item.rules_count, 0),
      enabled: items.reduce((sum, item) => sum + item.enabled_rules_count, 0),
    };
  });
  const { data: templateStats, loading: loadingTemplates } = useAsync(async () => {
    const { items } = await getPromptTemplates();
    return { total: items.length, active: items.filter(item => item.is_active).length };
  });
  const recentProjects = Array.isArray(projects) ? projects.slice(0, 6) : [];
  const recentTasks = activity?.recentTasks ?? [];
  const dateCounts = new Map<string, number>();
  const qualityTrendData = (activity?.qualityTrendData ?? []).map(point => {
    const day = new Date(point.date).toLocaleDateString(uiLocale(), { month: "short", day: "numeric" });
    const occurrence = (dateCounts.get(day) ?? 0) + 1;
    dateCounts.set(day, occurrence);
    return { ...point, axisLabel: occurrence === 1 ? day : `${day} #${occurrence}` };
  });
  const issueCounts = Object.entries(distribution?.issues_by_type ?? {}).filter(([, value]) => value > 0);
  const totalIssues = issueCounts.reduce((sum, [, value]) => sum + value, 0);
  const issueTypeData = issueCounts.map(([type, value]) => ({
    type,
    name: translate(issueTypes[type]?.name ?? type, { defaultValue: type }),
    color: issueTypes[type]?.color ?? "#6b7280",
    value,
    percentage: Math.round(value * 100 / totalIssues),
  }));
  const pendingStat = loadingStats ? "—" : 0;

  const getStatusBadge = (status: string) => {
    switch (status) {
      case 'completed':
        return <Badge className="cyber-badge-success">{translate("common:complete")}</Badge>;
      case 'running':
      case 'initializing':
      case 'planning':
      case 'indexing':
      case 'analyzing':
      case 'verifying':
      case 'reporting':
        return <Badge className="cyber-badge-info">{translate("common:running")}</Badge>;
      case 'failed':
        return <Badge className="cyber-badge-danger">{translate("common:failed")}</Badge>;
      case 'cancelled':
        return <Badge className="cyber-badge-muted">{translate("common:cancelled")}</Badge>;
      case 'paused':
        return <Badge className="cyber-badge-muted">{translate("common:paused")}</Badge>;
      default:
        return <Badge className="cyber-badge-muted">{translate("common:pending")}</Badge>;
    }
  };

  return (
    <div className="space-y-6 p-6 bg-background min-h-screen font-mono relative">
      {/* Grid background */}
      <div className="absolute inset-0 cyber-grid-subtle pointer-events-none" />

      {/* Demo Mode Warning */}
      {isDemoMode && (
        <div className="relative z-10 cyber-card p-4 border-amber-500/30 bg-amber-500/5">
          <div className="flex items-start gap-3">
            <AlertTriangle className="w-5 h-5 text-amber-700 dark:text-amber-400 mt-0.5" />
            <div className="text-sm text-foreground/80">
              {translate("dashboard:currentlyUsing")}<span className="text-amber-700 dark:text-amber-400 font-bold">{translate("common:demoMode")}</span>{translate("dashboard:showingDemoData")}
              <Link to="/admin" className="ml-2 text-primary font-bold hover:underline">
                {translate("dashboard:openSettings")}
              </Link>
            </div>
          </div>
        </div>
      )}

      {/* Stats Cards */}
      <div aria-busy={loadingStats} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 relative z-10">
        {/* Total Projects */}
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("dashboard:totalProjects")}</p>
              <p className="stat-value">{stats?.total_projects ?? pendingStat}</p>
              <p className="text-sm text-emerald-700 dark:text-emerald-400 mt-1 flex items-center gap-1">
                <span className="w-2 h-2 rounded-full bg-emerald-400" />
                {translate("common:active")} {stats?.active_projects ?? pendingStat}
              </p>
            </div>
            <div className="stat-icon text-primary">
              <Code className="w-6 h-6" />
            </div>
          </div>
        </div>

        {/* Audit Tasks */}
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("common:auditTasks")}</p>
              <p className="stat-value">{stats?.total_tasks ?? pendingStat}</p>
              <p className="text-sm text-emerald-700 dark:text-emerald-400 mt-1 flex items-center gap-1">
                <span className="w-2 h-2 rounded-full bg-emerald-400" />
                {translate("dashboard:completed")} {stats?.completed_tasks ?? pendingStat}
              </p>
            </div>
            <div className="stat-icon text-emerald-700 dark:text-emerald-400">
              <Activity className="w-6 h-6" />
            </div>
          </div>
        </div>

        {/* Issues Found */}
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("common:issuesFound")}</p>
              <p className="stat-value">{stats?.total_issues ?? pendingStat}</p>
              <p className="text-sm text-amber-700 dark:text-amber-400 mt-1 flex items-center gap-1">
                <span className="w-2 h-2 rounded-full bg-amber-400" />
                {translate("dashboard:resolved")} {stats?.resolved_issues ?? pendingStat}
              </p>
            </div>
            <div className="stat-icon text-amber-700 dark:text-amber-400">
              <AlertTriangle className="w-6 h-6" />
            </div>
          </div>
        </div>

        {/* Quality Score */}
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("common:averageQualityScore")}</p>
              <p className="stat-value">
                {stats?.avg_quality_score?.toFixed(1) ?? (loadingStats ? "—" : "0.0")}
              </p>
              {stats?.avg_quality_score ? (
                <p className="text-sm text-emerald-700 dark:text-emerald-400 mt-1 flex items-center gap-1">
                  <TrendingUp className="w-4 h-4" />
                  {translate("dashboard:continuousImprovement")}
                </p>
              ) : (
                <p className="text-sm text-muted-foreground mt-1">{translate(loadingStats ? "common:uiLoading" : "dashboard:noDataYet")}</p>
              )}
            </div>
            <div className="stat-icon text-violet-600 dark:text-violet-400">
              <Target className="w-6 h-6" />
            </div>
          </div>
        </div>
      </div>

      {/* Main Content */}
      <div className="grid grid-cols-1 xl:grid-cols-4 gap-4 relative z-10">
        {/* Left Content */}
        <div className="xl:col-span-3 space-y-4">
          {/* Charts */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Quality Trend */}
            <div className="cyber-card p-4">
              <div className="section-header">
                <TrendingUp className="w-5 h-5 text-primary" />
                <h3 className="section-title">{translate("dashboard:codeQualityTrend")}</h3>
              </div>
              {qualityTrendData.length > 0 ? (
                <ResponsiveContainer width="100%" height={220}>
                  <LineChart
                    margin={{ top: 16, right: 32, left: 0, bottom: 8 }}
                    data={qualityTrendData}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--cyber-border)" />
                    <XAxis dataKey="axisLabel" padding={{ left: 10, right: 18 }} stroke="var(--cyber-text-muted)" fontSize={11} tick={{ fontFamily: 'monospace' }} />
                    <YAxis stroke="var(--cyber-text-muted)" fontSize={11} domain={[0, 100]} tick={{ fontFamily: 'monospace' }} />
                    <Tooltip content={<QualityTrendTooltip />} />
                    <Line
                      type="monotone"
                      dataKey="score"
                      stroke="hsl(var(--primary))"
                      strokeWidth={2}
                      dot={{ fill: 'hsl(var(--primary))', stroke: 'var(--cyber-bg)', strokeWidth: 2, r: 4 }}
                      activeDot={{ r: 6, fill: 'hsl(var(--primary))' }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              ) : (
                <div className="empty-state h-[220px]">
                  <TrendingUp className="empty-state-icon" />
                  <p className="empty-state-description">{translate(loadingActivity ? "common:uiLoading" : "dashboard:noQualityTrendDataYet")}</p>
                </div>
              )}
            </div>

            {/* Issue Distribution */}
            <div className="cyber-card p-4">
              <div className="section-header">
                <BarChart3 className="w-5 h-5 text-violet-600 dark:text-violet-400" />
                <h3 className="section-title">{translate("dashboard:issuesByType")}</h3>
              </div>
              {issueTypeData.length > 0 ? (
                <div className="flex min-h-[220px] flex-wrap items-center justify-center gap-4">
                  <div className="min-w-0 flex-[1_1_10rem]">
                    <ResponsiveContainer width="100%" height={164}>
                      <PieChart>
                        <Pie
                          data={issueTypeData}
                          dataKey="value"
                          innerRadius={44}
                          outerRadius={72}
                          paddingAngle={issueTypeData.length > 1 ? 2 : 0}
                          stroke={issueTypeData.length > 1 ? "var(--cyber-bg)" : "none"}
                          strokeWidth={issueTypeData.length > 1 ? 2 : 0}
                          label={false}
                          labelLine={false}
                        >
                          {issueTypeData.map(entry => <Cell key={entry.type} fill={entry.color} />)}
                        </Pie>
                        <Tooltip content={<IssueDistributionTooltip />} />
                      </PieChart>
                    </ResponsiveContainer>
                  </div>
                  <ul aria-label={translate("dashboard:issuesByType")} className="min-w-0 flex-[1_1_11rem] space-y-2 text-xs">
                    {issueTypeData.map(entry => (
                      <li key={entry.type} className="flex items-center gap-2">
                        <IssueDistributionEntry {...entry} />
                      </li>
                    ))}
                  </ul>
                </div>
              ) : (
                <div className="empty-state h-[220px]">
                  <BarChart3 className="empty-state-icon" />
                  <p className="empty-state-description">{translate(loadingDistribution ? "common:uiLoading" : "dashboard:noIssueDistributionDataYet")}</p>
                </div>
              )}
            </div>
          </div>

          {/* Projects Overview */}
          <div className="cyber-card p-4">
            <div className="section-header">
              <FileText className="w-5 h-5 text-primary" />
              <h3 className="section-title">{translate("common:projectOverview")}</h3>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 2xl:grid-cols-3 gap-3">
              {recentProjects.length > 0 ? (
                recentProjects.map((project) => (
                  <Link
                    key={project.id}
                    to={`/projects/${project.id}`}
                    className="block p-4 rounded-lg transition-all group"
                    style={{
                      background: 'var(--cyber-bg-elevated)',
                      border: '1px solid var(--cyber-border)'
                    }}
                    onMouseOver={(e) => {
                      e.currentTarget.style.background = 'var(--cyber-hover-bg)';
                      e.currentTarget.style.borderColor = 'var(--cyber-border-accent)';
                    }}
                    onMouseOut={(e) => {
                      e.currentTarget.style.background = 'var(--cyber-bg-elevated)';
                      e.currentTarget.style.borderColor = 'var(--cyber-border)';
                    }}
                  >
                    <div className="flex items-start justify-between mb-2">
                      <h4 className="font-semibold text-foreground group-hover:text-primary transition-colors min-w-0 flex-1 line-clamp-2 break-words leading-snug" title={project.name}>
                        {project.name}
                      </h4>
                      <Badge className={`ml-2 shrink-0 px-2 py-0.5 text-xs ${project.is_active ? 'cyber-badge-success' : 'cyber-badge-muted'}`}>
                        {project.is_active ? translate("common:activeStatus") : translate("common:pausedStatus")}
                      </Badge>
                    </div>
                    <p className="text-sm text-muted-foreground line-clamp-2 mb-3">
                      {project.description || translate("dashboard:noDescription")}
                    </p>
                    <div className="flex items-center text-sm text-muted-foreground">
                      <Calendar className="w-4 h-4 mr-1" />
                      {new Date(project.created_at).toLocaleDateString(uiLocale())}
                    </div>
                  </Link>
                ))
              ) : (
                <div className="col-span-full empty-state">
                  <Code className="empty-state-icon" />
                  <p className="empty-state-title">{translate(loadingProjects ? "common:uiLoading" : "common:noProjectsYet")}</p>
                  {!loadingProjects && <p className="empty-state-description">{translate("dashboard:createYourFirstProjectToStartAuditing")}</p>}
                </div>
              )}
            </div>
          </div>

          {/* Recent Tasks */}
          <div className="cyber-card p-4">
            <div className="section-header">
              <Clock className="w-5 h-5 text-emerald-700 dark:text-emerald-400" />
              <h3 className="section-title">{translate("dashboard:recentTasks")}</h3>
              <Link to="/audit-tasks" className="ml-auto">
                <Button variant="ghost" size="sm" className="text-muted-foreground hover:text-foreground">
                  {translate("dashboard:viewAll")} <ArrowUpRight className="w-3 h-3 ml-1" />
                </Button>
              </Link>
            </div>
            <div className="space-y-2">
              {recentTasks.length > 0 ? (
                recentTasks.slice(0, 6).map((unified) => {
                  const isAgent = unified.kind === 'agent';
                  const task = unified.task;
                  const taskLink = isAgent ? `/agent-audit/${task.id}` : `/tasks/${task.id}`;
                  const taskName = isAgent
                    ? ((task as AgentTask).name || translate("common:unknownProject"))
                    : ((task as AuditTask).project?.name || translate("common:unknownProject"));
                  const score = task.quality_score?.toFixed(1) || '0.0';
                  const isRunning = isAgent
                    ? ['running', 'initializing', 'planning', 'indexing', 'analyzing', 'verifying', 'reporting'].includes(task.status)
                    : task.status === 'running';
                  const isCompleted = task.status === 'completed';

                  return (
                    <Link
                      key={`${unified.kind}-${task.id}`}
                      to={taskLink}
                      className="flex items-center justify-between p-3 rounded-lg transition-all group"
                      style={{
                        background: 'var(--cyber-bg-elevated)',
                      }}
                      onMouseOver={(e) => {
                        e.currentTarget.style.background = 'var(--cyber-hover-bg)';
                      }}
                      onMouseOut={(e) => {
                        e.currentTarget.style.background = 'var(--cyber-bg-elevated)';
                      }}
                    >
                      <div className="flex items-center gap-3">
                        <div className={`w-8 h-8 rounded-lg flex items-center justify-center ${
                          isCompleted ? 'bg-emerald-500/20 text-emerald-700 dark:text-emerald-400' :
                          isRunning ? 'bg-sky-500/20 text-sky-700 dark:text-sky-400' :
                          'bg-rose-500/20 text-rose-600 dark:text-rose-400'
                        }`}>
                          {isAgent ? <Bot className="w-4 h-4" /> :
                           isCompleted ? <Activity className="w-4 h-4" /> :
                           isRunning ? <Clock className="w-4 h-4" /> :
                           <AlertTriangle className="w-4 h-4" />}
                        </div>
                        <div>
                          <p className="text-base font-medium text-foreground group-hover:text-primary transition-colors">
                            {taskName}
                            {isAgent && <span className="ml-2 text-xs text-violet-600 dark:text-violet-400 font-mono">Agent</span>}
                          </p>
                          <p className="text-sm text-muted-foreground">
                            {translate("dashboard:qualityScore")} <span className="text-foreground">{score}</span>
                          </p>
                        </div>
                      </div>
                      {getStatusBadge(task.status)}
                    </Link>
                  );
                })
              ) : (
                <div className="empty-state">
                  <Activity className="empty-state-icon" />
                  <p className="empty-state-title">{translate(loadingActivity ? "common:uiLoading" : "dashboard:noTasksYet")}</p>
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Right Sidebar */}
        <div className="xl:col-span-1 space-y-4">
          {/* Quick Actions */}
          <div className="cyber-card p-4">
            <div className="section-header">
              <Zap className="w-5 h-5 text-primary" />
              <h3 className="section-title">{translate("dashboard:quickActions")}</h3>
            </div>
            <div className="space-y-2">
              <Link to="/agent-audit" className="block">
                <Button className="w-full justify-start cyber-btn-primary h-10 px-3 text-xs overflow-hidden">
                  <Bot className="w-4 h-4 mr-2 shrink-0" />
                  <span className="truncate">{translate("common:agentAuditHeading")}</span>
                </Button>
              </Link>
              <Link to="/instant-analysis" className="block">
                <Button variant="outline" className="w-full justify-start cyber-btn-outline h-10 px-3 text-xs overflow-hidden">
                  <Zap className="w-4 h-4 mr-2 shrink-0" />
                  <span className="truncate">{translate("dashboard:instantCodeAnalysis")}</span>
                </Button>
              </Link>
              <Link to="/projects" className="block">
                <Button variant="outline" className="w-full justify-start cyber-btn-outline h-10 px-3 text-xs overflow-hidden">
                  <GitBranch className="w-4 h-4 mr-2 shrink-0" />
                  <span className="truncate">{translate("dashboard:createProject")}</span>
                </Button>
              </Link>
              <Link to="/audit-tasks" className="block">
                <Button variant="outline" className="w-full justify-start cyber-btn-outline h-10 px-3 text-xs overflow-hidden">
                  <Shield className="w-4 h-4 mr-2 shrink-0" />
                  <span className="truncate">{translate("dashboard:startAuditTask")}</span>
                </Button>
              </Link>
            </div>
          </div>

          {/* System Status */}
          <div className="cyber-card p-4">
            <div className="section-header">
              <Cpu className="w-5 h-5 text-emerald-700 dark:text-emerald-400" />
              <h3 className="section-title">{translate("dashboard:systemStatus")}</h3>
            </div>
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground">{translate("dashboard:databaseMode")}</span>
                <Badge className={`
                  ${dbMode === 'api' ? 'cyber-badge-primary' :
                    dbMode === 'local' ? 'cyber-badge-info' :
                    dbMode === 'supabase' ? 'cyber-badge-success' :
                    'cyber-badge-muted'}
                `}>
                  {dbMode === 'api' ? translate("dashboard:backend") : dbMode === 'local' ? translate("dashboard:local") : dbMode === 'supabase' ? translate("dashboard:cloud") : translate("dashboard:demo")}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground">{translate("common:activeProjects")}</span>
                <span className="text-base font-bold text-foreground">{stats?.active_projects ?? pendingStat}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground">{translate("dashboard:runningTasks")}</span>
                <span className="text-base font-bold text-sky-700 dark:text-sky-400">
                  {loadingActivity ? "—" : recentTasks.filter(u => {
                    const s = u.task.status;
                    return s === 'running' || s === 'initializing' || s === 'planning' || s === 'indexing' || s === 'analyzing' || s === 'verifying' || s === 'reporting';
                  }).length}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground">{translate("dashboard:openIssues")}</span>
                <span className="text-base font-bold text-amber-700 dark:text-amber-400">
                  {stats ? stats.total_issues - stats.resolved_issues : pendingStat}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground flex items-center gap-1">
                  <Shield className="w-4 h-4" />
                  {translate("common:auditRules")}
                </span>
                <span className="text-base font-bold text-violet-600 dark:text-violet-400">
                  {loadingRules ? "—" : `${ruleStats?.enabled ?? 0}/${ruleStats?.total ?? 0}`}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground flex items-center gap-1">
                  <MessageSquare className="w-4 h-4" />
                  {translate("common:promptTemplate")}
                </span>
                <span className="text-base font-bold text-emerald-700 dark:text-emerald-400">
                  {loadingTemplates ? "—" : `${templateStats?.active ?? 0}/${templateStats?.total ?? 0}`}
                </span>
              </div>
            </div>
          </div>

          {/* Recent Activity */}
          <div className="cyber-card p-4">
            <div className="section-header">
              <Terminal className="w-5 h-5 text-amber-700 dark:text-amber-400" />
              <h3 className="section-title">{translate("dashboard:recentActivity")}</h3>
            </div>
            <div className="space-y-2">
              {recentTasks.length > 0 ? (
                recentTasks.slice(0, 3).map((unified) => {
                  const isAgent = unified.kind === 'agent';
                  const task = unified.task;
                  const taskLink = isAgent ? `/agent-audit/${task.id}` : `/tasks/${task.id}`;
                  const isRunning = isAgent
                    ? ['running', 'initializing', 'planning', 'indexing', 'analyzing', 'verifying', 'reporting'].includes(task.status)
                    : task.status === 'running';
                  const isCompleted = task.status === 'completed';
                  const isFailed = task.status === 'failed';

                  const timeAgo = (() => {
                    const now = new Date();
                    const taskDate = new Date(task.created_at);
                    const diffMs = now.getTime() - taskDate.getTime();
                    const diffMins = Math.floor(diffMs / 60000);
                    const diffHours = Math.floor(diffMs / 3600000);
                    const diffDays = Math.floor(diffMs / 86400000);

                    if (diffMins < 60) return translate("dashboard:minAgo", { diffMins });
                    if (diffHours < 24) return translate("dashboard:hrAgo", { diffHours });
                    return translate("dashboard:daysAgo", { diffDays });
                  })();

                  const statusText = isAgent
                    ? (isCompleted ? translate("dashboard:agentTaskCompleted") :
                       isRunning ? translate("dashboard:agentTaskRunning") :
                       isFailed ? translate("dashboard:agentTaskFailed") : translate("dashboard:agentTaskPending"))
                    : (isCompleted ? translate("dashboard:taskCompleted") :
                       isRunning ? translate("dashboard:taskRunning") :
                       isFailed ? translate("common:taskFailed") : translate("dashboard:taskPending"));

                  const taskName = isAgent
                    ? ((task as AgentTask).name || translate("common:unknownProject"))
                    : ((task as AuditTask).project?.name || translate("common:unknownProject"));
                  const issuesCount = isAgent
                    ? (task as AgentTask).findings_count
                    : (task as AuditTask).issues_count;

                  return (
                    <Link
                      key={`${unified.kind}-${task.id}`}
                      to={taskLink}
                      className={`block p-3 rounded-lg border transition-all ${
                        isCompleted ? 'bg-emerald-500/5 border-emerald-500/20 hover:border-emerald-500/40' :
                        isRunning ? 'bg-sky-500/5 border-sky-500/20 hover:border-sky-500/40' :
                        isFailed ? 'bg-rose-500/5 border-rose-500/20 hover:border-rose-500/40' :
                        'bg-muted/30 border-border hover:border-border'
                      }`}
                    >
                      <p className="text-base font-medium text-foreground">{statusText}</p>
                      <p className="text-sm text-muted-foreground mt-1 line-clamp-1">
                        {translate("dashboard:project")}{taskName}"
                        {isCompleted && issuesCount > 0 &&
                          translate("dashboard:issuesFound", { issuesCount })
                        }
                      </p>
                      <p className="text-sm text-muted-foreground/70 mt-1">{timeAgo}</p>
                    </Link>
                  );
                })
              ) : (
                <div className="empty-state py-6">
                  <Clock className="w-10 h-10 text-muted-foreground mb-2" />
                  <p className="text-base text-muted-foreground">{translate(loadingActivity ? "common:uiLoading" : "common:noActivityYet")}</p>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
