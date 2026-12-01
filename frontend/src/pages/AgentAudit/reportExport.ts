import i18n from "@/i18n";
import { marked } from "marked";
import type { AgentFinding } from "@/shared/api/agentTasks";
import { locationLabel } from "./workbench";

export interface ExportOptions {
  includeCodeSnippets: boolean;
  includeRemediation: boolean;
  includeMetadata: boolean;
  compactMode: boolean;
}

export const DEFAULT_EXPORT_OPTIONS: ExportOptions = {
  includeCodeSnippets: true,
  includeRemediation: true,
  includeMetadata: true,
  compactMode: false,
};

const codeFields = new Set(["code", "snippet", "codesnippet", "fixcode", "patch", "diff", "poccode", "pocoutput"]);
const remediationFields = new Set([
  "suggestion", "suggestions", "remediation", "recommendation", "recommendations", "fixdescription", "fixcode", "patch", "diff",
]);
const metadataFields = new Set([
  "id", "task", "taskid", "project", "projectid", "projectname", "system", "systeminfo", "candidateid", "sliceid", "signalid",
  "file", "filepath", "filename", "location", "linestart", "lineend", "linenumber", "columnnumber", "symbol", "createdat", "updatedat",
]);

function stripCodeFences(text: string): string {
  if (!text.includes("```") && !text.includes("~~~")) return text;
  let fence = "";
  return text.split(/\r?\n/).filter(line => {
    const marker = /^\s*(?:>\s*)*(?:(?:[-+*]|\d+[.)])\s+)?(`{3,}|~{3,})(.*)$/.exec(line);
    if (fence) {
      if (marker && marker[1].startsWith(fence) && !marker[2].trim()) fence = "";
      return false;
    }
    if (!marker) return true;
    fence = marker[1];
    return false;
  }).join("\n");
}

// Use the report endpoint's structured fields so text inside a snippet or a
// multiline suggestion cannot masquerade as a new Markdown section.
export function serializeReportJson(data: unknown, options: ExportOptions): string {
  let report = typeof data === "string" ? JSON.parse(data) : data;
  if (!report || typeof report !== "object" || Array.isArray(report)) throw new Error("Invalid report");
  if (!options.includeMetadata) {
    const { security_score, total_findings, verified_findings, findings_rejected_fp, severity_distribution } = report.summary ?? {};
    report = {
      summary: { security_score, total_findings, verified_findings, findings_rejected_fp, severity_distribution },
      findings: report.findings,
    };
  }
  return JSON.stringify(report, (key, value) => {
    const field = key.replace(/_/g, "").toLowerCase();
    if (!options.includeMetadata && (metadataFields.has(field) || field.endsWith("metadata"))) return undefined;
    if (!options.includeRemediation && remediationFields.has(field)) return undefined;
    if (!options.includeCodeSnippets) {
      if (codeFields.has(field)) return undefined;
      if (typeof value === "string") return stripCodeFences(value);
    }
    return value;
  }, options.compactMode ? undefined : 2);
}

interface FilteredReport {
  report_metadata?: {
    project_name?: string;
    task_id?: string;
    engine_version?: string;
    engine_mode?: string;
    task_status?: string;
  };
  summary?: {
    security_score?: number;
    total_findings?: number;
    verified_findings?: number;
    findings_rejected_fp?: number;
    slices_completed?: number;
    slices_total?: number;
  };
  findings: Partial<AgentFinding>[];
}

function fenced(code: string, language = "") {
  let longest = 2;
  for (const match of code.matchAll(/`+/g)) longest = Math.max(longest, match[0].length);
  const fence = "`".repeat(longest + 1);
  return [fence + language, code, fence].join("\n");
}

export function filteredReportMarkdown(json: string): string {
  const { report_metadata: meta, summary, findings }: FilteredReport = JSON.parse(json);
  if (!Array.isArray(findings)) throw new Error("Missing report findings");
  const blocks = [`# ${i18n.t("agent:securityAuditReport")}${meta?.project_name ? " — " + meta.project_name : ""}`];
  function field(label: string, value: unknown) {
    if (value != null && value !== "") blocks.push(`**${label}**: ${value}`);
  }
  field("ID", meta?.task_id);
  field(i18n.t("agent:analysisEngine"), [meta?.engine_version, meta?.engine_mode].filter(Boolean).join(" / "));
  field(i18n.t("common:uiStatus"), meta?.task_status);
  field(i18n.t("common:securityScore"), summary?.security_score);
  field(i18n.t("agent:findings"), summary?.total_findings ?? findings.length);
  field(i18n.t("common:verified"), summary?.verified_findings);
  field(i18n.t("agent:criticRejectedFalsePositives"), summary?.findings_rejected_fp);
  if (summary?.slices_total != null) field(i18n.t("agent:sliceCoverage"), `${summary.slices_completed ?? 0}/${summary.slices_total}`);
  blocks.push(`## ${i18n.t("agent:vulnerabilityFindings")}`);
  for (const [index, finding] of findings.entries()) {
    blocks.push(`### ${index + 1}. [${(finding.severity ?? "").toUpperCase()}] ${finding.title ?? ""}`);
    field("CWE", [finding.vulnerability_type, finding.cwe_id].filter(Boolean).join(" / "));
    field(i18n.t("agent:sourceLocation"), locationLabel(finding.file_path ?? null, finding.line_start, finding.line_end));
    field(i18n.t("agent:verification"), finding.verification_tier);
    field(i18n.t("agent:criticReview"), finding.critic_verdict);
    if (finding.description) blocks.push(finding.description);
    field(i18n.t("agent:verdictRationale"), finding.critic_reasoning);
    if (finding.evidence_chain?.length) {
      blocks.push(`**${i18n.t("agent:crossFileEvidenceChain")}**`);
      for (const step of finding.evidence_chain) {
        blocks.push([`${step.step}. **[${step.role}]**`, locationLabel(step.file_path, step.line_start, step.line_end), step.symbol, step.explanation].filter(Boolean).join(" "));
        if (step.code_snippet) blocks.push(fenced(step.code_snippet));
      }
    } else if (finding.code_snippet) blocks.push(fenced(finding.code_snippet));
    field(i18n.t("common:remediation"), finding.suggestion);
    if (finding.fix_code) blocks.push(fenced(finding.fix_code, "diff"));
  }
  return blocks.join("\n\n") + "\n";
}

// Remove layout separators while preserving paragraph boundaries and code whitespace.
export function compactMarkdown(markdown: string): string {
  const blocks = marked.lexer(markdown).filter(token => token.type !== "space" && token.type !== "hr");
  return blocks.map((token, index) => {
    const gap = index && token.type === "paragraph" && blocks[index - 1].type === "paragraph" ? "\n" : "";
    return gap + token.raw.trimEnd();
  }).join("\n") + "\n";
}
