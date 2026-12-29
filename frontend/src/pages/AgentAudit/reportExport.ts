import i18n from "@/i18n";
import { Marked, marked } from "marked";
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

export const escapeHtml = (value: string): string =>
  value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");

export const safeReportUrl = (href?: string | null, allowMailto = true): string | null => {
  if (!href) return null;
  const trimmed = href.trim();
  if (trimmed.startsWith("#") || (trimmed.startsWith("/") && !trimmed.startsWith("//"))) return trimmed;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") return trimmed;
    if (allowMailto && parsed.protocol === "mailto:") return trimmed;
    return null;
  } catch {
    return null;
  }
};

const ALLOWED_REPORT_HTML_TAGS = new Set([
  "h1", "h2", "h3", "h4", "h5", "h6",
  "p", "br", "hr",
  "ul", "ol", "li",
  "blockquote", "pre", "code",
  "strong", "b", "em", "i", "del", "s",
  "table", "thead", "tbody", "tr", "th", "td",
  "a", "img", "span", "div", "input",
]);

const DROP_REPORT_HTML_TAGS = new Set([
  "script", "style", "iframe", "object", "embed", "svg", "math",
  "noscript", "template", "textarea", "title", "xmp", "form", "base", "meta", "link",
]);

export function sanitizeReportHtml(rawHtml: string): string {
  if (typeof DOMParser === "undefined") return escapeHtml(rawHtml);
  const parsed = new DOMParser().parseFromString(rawHtml, "text/html");
  const outDoc = parsed.implementation.createHTMLDocument("");
  const container = outDoc.createElement("div");

  const cleanNode = (node: Node, target: HTMLElement): void => {
    if (node.nodeType === Node.TEXT_NODE) {
      target.appendChild(outDoc.createTextNode(node.textContent || ""));
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const element = node as Element;
    const tag = element.tagName.toLowerCase();
    if (DROP_REPORT_HTML_TAGS.has(tag)) return;
    if (!ALLOWED_REPORT_HTML_TAGS.has(tag)) {
      for (const child of Array.from(element.childNodes)) cleanNode(child, target);
      return;
    }
    if (tag === "input") {
      if ((element.getAttribute("type") || "").toLowerCase() !== "checkbox") return;
      const checkbox = outDoc.createElement("input");
      checkbox.setAttribute("type", "checkbox");
      checkbox.setAttribute("disabled", "");
      if (element.hasAttribute("checked")) checkbox.setAttribute("checked", "");
      target.appendChild(checkbox);
      return;
    }
    if (tag === "a") {
      const safeHref = safeReportUrl(element.getAttribute("href"), true);
      if (!safeHref) {
        for (const child of Array.from(element.childNodes)) cleanNode(child, target);
        return;
      }
      const anchor = outDoc.createElement("a");
      anchor.setAttribute("href", safeHref);
      const title = element.getAttribute("title");
      if (title) anchor.setAttribute("title", title);
      anchor.setAttribute("target", "_blank");
      anchor.setAttribute("rel", "noopener noreferrer");
      for (const child of Array.from(element.childNodes)) cleanNode(child, anchor);
      target.appendChild(anchor);
      return;
    }
    if (tag === "img") {
      const safeSrc = safeReportUrl(element.getAttribute("src"), false);
      const alt = element.getAttribute("alt") || "";
      if (!safeSrc) {
        if (alt) target.appendChild(outDoc.createTextNode(alt));
        return;
      }
      const img = outDoc.createElement("img");
      img.setAttribute("src", safeSrc);
      img.setAttribute("alt", alt);
      const title = element.getAttribute("title");
      if (title) img.setAttribute("title", title);
      target.appendChild(img);
      return;
    }

    const cleanEl = outDoc.createElement(tag);
    if ((tag === "code" || tag === "pre") && element.hasAttribute("class")) {
      const safeClasses = (element.getAttribute("class") || "")
        .split(/\s+/)
        .filter(cls => /^language-[a-z0-9_+-]+$/i.test(cls));
      if (safeClasses.length) cleanEl.setAttribute("class", safeClasses.join(" "));
    }
    if ((tag === "th" || tag === "td") && element.hasAttribute("align")) {
      const align = (element.getAttribute("align") || "").toLowerCase();
      if (align === "left" || align === "center" || align === "right") {
        cleanEl.setAttribute("align", align);
      }
    }
    if (tag === "ol" && element.hasAttribute("start")) {
      const start = element.getAttribute("start") || "";
      if (/^\d+$/.test(start)) cleanEl.setAttribute("start", start);
    }
    for (const child of Array.from(element.childNodes)) cleanNode(child, cleanEl);
    target.appendChild(cleanEl);
  };

  for (const child of Array.from(parsed.body.childNodes)) cleanNode(child, container);
  return container.innerHTML;
}

export async function renderMarkdownToSafeHtml(markdown: string): Promise<string> {
  const safeMarked = new Marked({
    renderer: {
      html({ text }) {
        return escapeHtml(text);
      },
      text(token) {
        if ("tokens" in token && token.tokens) {
          return this.parser.parseInline(token.tokens);
        }
        return escapeHtml(token.raw ?? token.text);
      },
      link({ href, title, tokens }) {
        const label = this.parser.parseInline(tokens);
        const safeHref = safeReportUrl(href, true);
        if (!safeHref) return label;
        const titleAttr = title ? ` title="${escapeHtml(title)}"` : "";
        return `<a href="${escapeHtml(safeHref)}"${titleAttr} target="_blank" rel="noopener noreferrer">${label}</a>`;
      },
      image({ href, title, text }) {
        const safeHref = safeReportUrl(href, false);
        if (!safeHref) return escapeHtml(text || "");
        const titleAttr = title ? ` title="${escapeHtml(title)}"` : "";
        return `<img src="${escapeHtml(safeHref)}" alt="${escapeHtml(text || "")}"${titleAttr} />`;
      },
    },
  });
  const rendered = await safeMarked.parse(markdown);
  return sanitizeReportHtml(rendered);
}
