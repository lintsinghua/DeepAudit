/**
 * Dashboard Page
 * Cyberpunk Terminal Aesthetic
 */

import { uiLocale } from "@/i18n";
import { useTranslation } from "react-i18next";
import { useState, useEffect } from "react";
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
import type { Project, AuditTask, ProjectStats, UnifiedTask } from "@/shared/types";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { getRuleSets } from "@/shared/api/rules";
import { getPromptTemplates } from "@/shared/api/prompts";
import { getAgentTasks, type AgentTask } from "@/shared/api/agentTasks";

export default function Dashboard() {
  const { t: translate } = useTranslation();
  const [stats, setStats] = useState<ProjectStats | null>(null);
  const [recentProjects, setRecentProjects] = useState<Project[]>([]);
  const [recentTasks, setRecentTasks] = useState<UnifiedTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [issueTypeData, setIssueTypeData] = useState<Array<{ name: string; value: number; color: string }>>([]);
  const [qualityTrendData, setQualityTrendData] = useState<Array<{ date: string; score: number }>>([]);
  const [ruleStats, setRuleStats] = useState({ total: 0, enabled: 0 });
  const [templateStats, setTemplateStats] = useState({ total: 0, active: 0 });

  useEffect(() => {
    loadDashboardData();
  }, []);

  const loadDashboardData = async () => {
    try {
      setLoading(true);

      const results = await Promise.allSettled([
        api.getProjectStats(),
        api.getProjects(),
        api.getAuditTasks(),
        getAgentTasks({ limit: 10 })
      ]);

      if (results[0].status === 'fulfilled') {
        setStats(results[0].value);
      } else {
        setStats({
          total_projects: 0,
          active_projects: 0,
          total_tasks: 0,
          completed_tasks: 0,
          total_issues: 0,
          resolved_issues: 0,
          avg_quality_score: 0
        });
      }

      if (results[1].status === 'fulfilled') {
        setRecentProjects(Array.isArray(results[1].value) ? results[1].value.slice(0, 6) : []);
      } else {
        setRecentProjects([]);
      }

      let tasks: AuditTask[] = [];
      if (results[2].status === 'fulfilled') {
        tasks = Array.isArray(results[2].value) ? results[2].value : [];
      }

      let agentTasksList: AgentTask[] = [];
      if (results[3].status === 'fulfilled') {
        agentTasksList = Array.isArray(results[3].value) ? results[3].value : [];
      }

      // 合并两种任务并按创建时间排序
      const unified: UnifiedTask[] = [
        ...tasks.map((t) => ({ kind: "audit" as const, task: t })),
        ...agentTasksList.map((t) => ({ kind: "agent" as const, task: t })),
      ];
      unified.sort((a, b) => new Date(b.task.created_at).getTime() - new Date(a.task.created_at).getTime());
      setRecentTasks(unified.slice(0, 10));

      // 质量趋势：合并两种任务
      const allCompletedTasks = [
        ...tasks.filter(t => t.completed_at && t.quality_score > 0)
          .map(t => ({ date: t.completed_at!, score: t.quality_score })),
        ...agentTasksList.filter(t => t.completed_at && t.quality_score > 0)
          .map(t => ({ date: t.completed_at!, score: t.quality_score })),
      ];
      if (allCompletedTasks.length > 0) {
        const trendData = allCompletedTasks
          .sort((a, b) => new Date(a.date).getTime() - new Date(b.date).getTime())
          .slice(-6)
          .map(t => ({
            date: t.date,
            score: t.score
          }));
        setQualityTrendData(trendData);
      } else {
        setQualityTrendData([]);
      }

      try {
        const allIssues = await Promise.all(
          tasks.map(task => api.getAuditIssues(task.id).catch(() => []))
        );
        const flatIssues = allIssues.flat();

        if (flatIssues.length > 0) {
          const typeCount: Record<string, number> = {};
          flatIssues.forEach(issue => {
            typeCount[issue.issue_type] = (typeCount[issue.issue_type] || 0) + 1;
          });

          const typeMap: Record<string, { name: string; color: string }> = {
            security: { name: "dashboard:securityIssues", color: '#f43f5e' },
            bug: { name: "dashboard:potentialBugs", color: '#f97316' },
            performance: { name: "dashboard:performanceIssues", color: '#eab308' },
            style: { name: "common:codeStyle", color: '#3b82f6' },
            maintainability: { name: "common:maintainability", color: '#8b5cf6' }
          };

          const issueData = Object.entries(typeCount).map(([type, count]) => ({
            name: typeMap[type]?.name || type,
            value: count,
            color: typeMap[type]?.color || '#6b7280'
          }));

          setIssueTypeData(issueData);
        } else {
          setIssueTypeData([]);
        }
      } catch (error) {
        setIssueTypeData([]);
      }

      try {
        const [rulesRes, promptsRes] = await Promise.all([
          getRuleSets(),
          getPromptTemplates(),
        ]);
        const totalRules = rulesRes.items.reduce((acc, rs) => acc + rs.rules_count, 0);
        const enabledRules = rulesRes.items.reduce((acc, rs) => acc + rs.enabled_rules_count, 0);
        setRuleStats({ total: totalRules, enabled: enabledRules });
        setTemplateStats({
          total: promptsRes.items.length,
          active: promptsRes.items.filter(t => t.is_active).length
        });
      } catch (error) {
        console.error('Could not load rule and template statistics:', error);
      }
    } catch (error) {
      console.error('Could not load dashboard data:', error);
      toast.error(translate("dashboard:couldNotLoadData"));
    } finally {
      setLoading(false);
    }
  };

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

  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-[60vh]">
        <div className="text-center space-y-4">
          <div className="loading-spinner mx-auto" />
          <p className="text-muted-foreground font-mono text-base uppercase tracking-wider">{translate("dashboard:loadingData")}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6 p-6 bg-background min-h-screen font-mono relative">
      {/* Grid background */}
      <div className="absolute inset-0 cyber-grid-subtle pointer-events-none" />

      {/* Demo Mode Warning */}
      {isDemoMode && (
        <div className="relative z-10 cyber-card p-4 border-amber-500/30 bg-amber-500/5">
          <div className="flex items-start gap-3">
            <AlertTriangle className="w-5 h-5 text-amber-400 mt-0.5" />
            <div className="text-sm text-foreground/80">
              {translate("dashboard:currentlyUsing")}<span className="text-amber-400 font-bold">{translate("common:demoMode")}</span>{translate("dashboard:showingDemoData")}
              <Link to="/admin" className="ml-2 text-primary font-bold hover:underline">
                {translate("dashboard:openSettings")}
              </Link>
            </div>
          </div>
        </div>
      )}

      {/* Stats Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 relative z-10">
        {/* Total Projects */}
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("dashboard:totalProjects")}</p>
              <p className="stat-value">{stats?.total_projects || 0}</p>
              <p className="text-sm text-emerald-400 mt-1 flex items-center gap-1">
                <span className="w-2 h-2 rounded-full bg-emerald-400" />
                {translate("common:active")} {stats?.active_projects || 0}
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
              <p className="stat-value">{stats?.total_tasks || 0}</p>
              <p className="text-sm text-emerald-400 mt-1 flex items-center gap-1">
                <span className="w-2 h-2 rounded-full bg-emerald-400" />
                {translate("dashboard:completed")} {stats?.completed_tasks || 0}
              </p>
            </div>
            <div className="stat-icon text-emerald-400">
              <Activity className="w-6 h-6" />
            </div>
          </div>
        </div>

        {/* Issues Found */}
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("common:issuesFound")}</p>
              <p className="stat-value">{stats?.total_issues || 0}</p>
              <p className="text-sm text-amber-400 mt-1 flex items-center gap-1">
                <span className="w-2 h-2 rounded-full bg-amber-400" />
                {translate("dashboard:resolved")} {stats?.resolved_issues || 0}
              </p>
            </div>
            <div className="stat-icon text-amber-400">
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
                {stats?.avg_quality_score ? stats.avg_quality_score.toFixed(1) : '0.0'}
              </p>
              {stats?.avg_quality_score ? (
                <p className="text-sm text-emerald-400 mt-1 flex items-center gap-1">
                  <TrendingUp className="w-4 h-4" />
                  {translate("dashboard:continuousImprovement")}
                </p>
              ) : (
                <p className="text-sm text-muted-foreground mt-1">{translate("dashboard:noDataYet")}</p>
              )}
            </div>
            <div className="stat-icon text-violet-400">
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
                    margin={{ top: 5, right: 20, left: 0, bottom: 5 }}
                    data={qualityTrendData.map(point => ({
                      ...point, date: new Date(point.date).toLocaleDateString(uiLocale(), { month: "short", day: "numeric" }),
                    }))}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--cyber-border)" />
                    <XAxis dataKey="date" stroke="var(--cyber-text-muted)" fontSize={11} tick={{ fontFamily: 'monospace' }} />
                    <YAxis stroke="var(--cyber-text-muted)" fontSize={11} domain={[0, 100]} tick={{ fontFamily: 'monospace' }} />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--cyber-bg-elevated)',
                        border: '1px solid var(--cyber-border)',
                        borderRadius: '4px',
                        fontFamily: 'monospace',
                        fontSize: '12px',
                        color: 'var(--cyber-text)'
                      }}
                    />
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
                  <p className="empty-state-description">{translate("dashboard:noQualityTrendDataYet")}</p>
                </div>
              )}
            </div>

            {/* Issue Distribution */}
            <div className="cyber-card p-4">
              <div className="section-header">
                <BarChart3 className="w-5 h-5 text-violet-400" />
                <h3 className="section-title">{translate("dashboard:issuesByType")}</h3>
              </div>
              {issueTypeData.length > 0 ? (
                <ResponsiveContainer width="100%" height={220}>
                  <PieChart>
                    <Pie
                      data={issueTypeData.map(item => ({ ...item, name: translate(item.name, { defaultValue: item.name }) }))}
                      cx="50%"
                      cy="50%"
                      labelLine={false}
                      label={({ name, percent }) => `${name} ${(percent * 100).toFixed(0)}%`}
                      outerRadius={70}
                      dataKey="value"
                      stroke="var(--cyber-bg)"
                      strokeWidth={2}
                    >
                      {issueTypeData.map((entry) => (
                        <Cell key={`cell-${entry.name}`} fill={entry.color} />
                      ))}
                    </Pie>
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--cyber-bg-elevated)',
                        border: '1px solid var(--cyber-border)',
                        borderRadius: '4px',
                        fontFamily: 'monospace',
                        fontSize: '12px',
                        color: 'var(--cyber-text)'
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
              ) : (
                <div className="empty-state h-[220px]">
                  <BarChart3 className="empty-state-icon" />
                  <p className="empty-state-description">{translate("dashboard:noIssueDistributionDataYet")}</p>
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
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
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
                      <h4 className="font-semibold text-foreground group-hover:text-primary transition-colors truncate">
                        {project.name}
                      </h4>
                      <Badge className={`ml-2 flex-shrink-0 ${project.is_active ? 'cyber-badge-success' : 'cyber-badge-muted'}`}>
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
                  <p className="empty-state-title">{translate("common:noProjectsYet")}</p>
                  <p className="empty-state-description">{translate("dashboard:createYourFirstProjectToStartAuditing")}</p>
                </div>
              )}
            </div>
          </div>

          {/* Recent Tasks */}
          <div className="cyber-card p-4">
            <div className="section-header">
              <Clock className="w-5 h-5 text-emerald-400" />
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
                          isCompleted ? 'bg-emerald-500/20 text-emerald-400' :
                          isRunning ? 'bg-sky-500/20 text-sky-400' :
                          'bg-rose-500/20 text-rose-400'
                        }`}>
                          {isAgent ? <Bot className="w-4 h-4" /> :
                           isCompleted ? <Activity className="w-4 h-4" /> :
                           isRunning ? <Clock className="w-4 h-4" /> :
                           <AlertTriangle className="w-4 h-4" />}
                        </div>
                        <div>
                          <p className="text-base font-medium text-foreground group-hover:text-primary transition-colors">
                            {taskName}
                            {isAgent && <span className="ml-2 text-xs text-violet-400 font-mono">Agent</span>}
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
                  <p className="empty-state-title">{translate("dashboard:noTasksYet")}</p>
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
              <Cpu className="w-5 h-5 text-emerald-400" />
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
                <span className="text-base font-bold text-foreground">{stats?.active_projects || 0}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground">{translate("dashboard:runningTasks")}</span>
                <span className="text-base font-bold text-sky-400">
                  {recentTasks.filter(u => {
                    const s = u.task.status;
                    return s === 'running' || s === 'initializing' || s === 'planning' || s === 'indexing' || s === 'analyzing' || s === 'verifying' || s === 'reporting';
                  }).length}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground">{translate("dashboard:openIssues")}</span>
                <span className="text-base font-bold text-amber-400">
                  {stats ? stats.total_issues - stats.resolved_issues : 0}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground flex items-center gap-1">
                  <Shield className="w-4 h-4" />
                  {translate("common:auditRules")}
                </span>
                <span className="text-base font-bold text-violet-400">
                  {ruleStats.enabled}/{ruleStats.total}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-base text-muted-foreground flex items-center gap-1">
                  <MessageSquare className="w-4 h-4" />
                  {translate("common:promptTemplate")}
                </span>
                <span className="text-base font-bold text-emerald-400">
                  {templateStats.active}/{templateStats.total}
                </span>
              </div>
            </div>
          </div>

          {/* Recent Activity */}
          <div className="cyber-card p-4">
            <div className="section-header">
              <Terminal className="w-5 h-5 text-amber-400" />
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
                  <p className="text-base text-muted-foreground">{translate("common:noActivityYet")}</p>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
