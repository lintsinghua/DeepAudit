import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { AlertTriangle, CheckCircle, FileText } from "lucide-react";

import { IssueStatusMenu, issueStatusLabel } from "@/components/audit/IssueStatusMenu";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { AUDIT_ISSUE_STATUSES } from "@/shared/constants";
import type { IssuesSummary, LatestProblem } from "@/shared/types";

const agentStatusOptions = ["fixed", "wont_fix", "false_positive", "new"] as const;

export function ProjectIssuesTab(props: {
  hasAnyTasks: boolean;
  issuesSummary: IssuesSummary;
  loading: boolean;
  latestProblems: LatestProblem[];
  formatDate: (dateString: string) => string;
  onStatusChange?: (problem: LatestProblem, newStatus: string) => void;
}) {
  const { t: translate } = useTranslation();
  const { hasAnyTasks, issuesSummary, loading, latestProblems, formatDate, onStatusChange } = props;

  return (
    <>
      <div className="flex items-center justify-between">
        <div className="section-header mb-0 pb-0 border-0">
          <AlertTriangle className="w-5 h-5 text-amber-400" />
          <h3 className="section-title">{translate("projects:latestFindings")}</h3>
        </div>
        {hasAnyTasks && (
          <p className="text-sm text-muted-foreground font-mono">
            {translate("projects:auditSummary", { audits: issuesSummary.completedAuditTasksCount, agents: issuesSummary.completedAgentTasksCount })}
            {issuesSummary.isLimited ? translate("projects:showingTheLatestOfEach", { maxTasks: issuesSummary.maxTasks }) : ""}
            {translate("projects:findingTotal", { count: latestProblems.length })}
          </p>
        )}
      </div>

      {loading ? (
        <div className="text-center py-12">
          <div className="loading-spinner mx-auto mb-4"></div>
          <p className="text-muted-foreground font-mono">{translate("projects:loadingIssues")}</p>
        </div>
      ) : latestProblems.length > 0 ? (
        <div className="space-y-4">
          {latestProblems.map((issue, index) => (
            <div key={index} className="cyber-card p-4 hover:border-border transition-all">
              <div className="flex items-start justify-between">
                <div className="flex items-start space-x-3">
                  <div
                    className={`w-8 h-8 rounded-lg flex items-center justify-center ${issue.severity === "critical"
                      ? "bg-rose-500/20 text-rose-600 dark:text-rose-400"
                      : issue.severity === "high"
                        ? "bg-orange-500/20 text-orange-600 dark:text-orange-400"
                        : issue.severity === "medium"
                          ? "bg-amber-500/20 text-amber-600 dark:text-amber-400"
                          : "bg-sky-500/20 text-sky-600 dark:text-sky-400"
                      }`}
                  >
                    <AlertTriangle className="w-4 h-4" />
                  </div>
                  <div>
                    <h4 className="font-bold text-base text-foreground mb-1 uppercase">{issue.title}</h4>
                    <div className="flex items-center space-x-2 text-xs text-muted-foreground font-mono">
                      <span className="bg-muted px-2 py-0.5 rounded border border-border">
                        {issue.file_path || translate("projects:unknownFile")}
                        {issue.line_number != null
                          ? issue.line_end != null && issue.line_end !== issue.line_number
                            ? `:${issue.line_number}-${issue.line_end}`
                            : `:${issue.line_number}`
                          : ""}
                      </span>
                      <span>{issue.category || "-"}</span>
                      {issue.task_created_at && (
                        <span className="bg-muted px-2 py-0.5 rounded border border-border">
                          {issue.kind === "agent" ? "Agent" : "Audit"} {issue.task_id?.slice(0, 8)} /{" "}
                          {formatDate(issue.task_created_at)}
                        </span>
                      )}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Link to={issue.kind === "agent" ? `/agent-audit/${issue.task_id}` : `/tasks/${issue.task_id}`}>
                    <Button variant="outline" size="sm" className="cyber-btn-outline">
                      <FileText className="w-4 h-4 mr-2" />
                      {translate("projects:viewTask")}
                    </Button>
                  </Link>
                  {onStatusChange ? (
                    <IssueStatusMenu status={issue.status}
                      options={issue.kind === "audit" ? AUDIT_ISSUE_STATUSES : agentStatusOptions}
                      onChange={status => onStatusChange(issue, status)} />
                  ) : <Badge className="cyber-badge-muted">{issueStatusLabel(issue.status)}</Badge>}
                  <Badge
                    className={`
                      ${issue.severity === "critical"
                        ? "severity-critical"
                        : issue.severity === "high"
                          ? "severity-high"
                          : issue.severity === "medium"
                            ? "severity-medium"
                            : "severity-low"}
                      font-bold uppercase px-2 py-1 rounded text-xs
                    `}
                  >
                    {issue.severity === "critical" ? translate("common:critical") : issue.severity === "high" ? translate("common:high") : issue.severity === "medium" ? translate("common:medium") : translate("common:low")}
                  </Badge>
                </div>
              </div>
              <p className="mt-3 text-sm text-muted-foreground font-mono border-t border-border pt-3">{issue.description || "-"}</p>
            </div>
          ))}
        </div>
      ) : (
        <div className="cyber-card p-12 text-center">
          <CheckCircle className="w-16 h-16 text-emerald-600 dark:text-emerald-500 mx-auto mb-4" />
          <h3 className="text-lg font-bold text-foreground mb-2 uppercase">{translate("common:noIssuesFound")}</h3>
          <p className="text-sm text-muted-foreground font-mono">{translate("projects:noIssuesFoundInTheLatestAuditOrNo")}</p>
        </div>
      )}
    </>
  );
}
