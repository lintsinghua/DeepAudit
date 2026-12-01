import { afterEach, describe, expect, it, vi } from "vitest";
import { AxiosError, AxiosHeaders } from "axios";
import { parseAiExplain } from "../parseAiExplain";
import { compactMarkdown, DEFAULT_EXPORT_OPTIONS, filteredReportMarkdown, serializeReportJson } from "@/pages/AgentAudit/reportExport";

afterEach(() => vi.restoreAllMocks());

it("scrubs legacy storage and sanitizes console output, listeners and persistent logs", async () => {
  const originalError = vi.spyOn(console, "error").mockImplementation(() => {});
  const originalLog = vi.spyOn(console, "log").mockImplementation(() => {});
  localStorage.setItem("app_logs", JSON.stringify([{
    id: "legacy", timestamp: 1, level: "ERROR", category: "SYSTEM",
    message: "Authorization: Bearer private-legacy",
    data: { headers: { Authorization: "Bearer private-stored" } },
    url: "/login?returnTo=%2Faccount%3Ftoken%3Dprivate-nested",
  }, { message: "invalid date Bearer private-invalid" }]));
  const { logger, LogCategory } = await import("../logger");
  expect(localStorage.getItem("app_logs")).not.toContain("private-");
  expect(logger.getLogs()).toHaveLength(1);
  const listener = vi.fn();
  const remove = logger.addListener(listener);
  const error = new AxiosError("Network error", "ERR_NETWORK", {
    method: "post", url: "/config/me?api_key=private-query",
    headers: new AxiosHeaders({ Authorization: "Bearer private-header" }), data: "private-body",
  });
  const data = {
    config: { headers: { "X-Tenant": "private-custom-header" } },
    headers: [["X-API-Key", "private-header-tuple"]],
    credentials: [{ Cookie: "private-cookie", password: "private-password", apiKey: "private-key",
      api_key: "private-key2", access_token: "private-token", clientSecret: "private-secret" }],
    error, serialized: error.toJSON(), circular: {} as { self?: unknown },
  };
  data.circular.self = data.circular;
  logger.error(LogCategory.API_CALL, "Failed with Bearer private-message", data);
  console.error("Cookie: session=private-session; csrf=private-csrf", error);
  console.error("Authorization: %s", "private-console-argument");
  const entry = listener.mock.calls[0][0];
  expect(entry.data.config.headers).toBe("[REDACTED]");
  expect(entry.data.error).toEqual({ message: "Network error", code: "ERR_NETWORK", method: "post", url: "/config/me" });
  expect(entry.data.serialized).toMatchObject({ code: "ERR_NETWORK", url: "/config/me" });
  for (const output of [localStorage.getItem("app_logs"), logger.exportLogsAsJson(), logger.exportLogsAsCsv(),
    JSON.stringify(listener.mock.calls), JSON.stringify(originalError.mock.calls), JSON.stringify(originalLog.mock.calls)]) {
    expect(output).not.toContain("private-");
    expect(output).toContain("[REDACTED]");
  }
  remove();
  logger.clearLogs();
  expect(localStorage.getItem("app_logs")).toBeNull();
});

describe("AI explanations", () => {
  it("renders strings, malformed JSON and unexpected shapes as text", () => {
    for (const value of ["unstructured", "{invalid", { what: { nested: 1 } }, { xai: ["wrong"] }, [1, 2], null]) {
      expect(typeof parseAiExplain(value)).toBe("string");
    }
    expect(parseAiExplain({ what: { nested: 1 } })).toContain("nested");
    expect(parseAiExplain("unstructured")).toBe("unstructured");
    expect(parseAiExplain(JSON.stringify({ xai: { what: 0, why: false, how: " fix " } })))
      .toEqual({ what: "0", why: "false", how: "fix" });
  });

  it("only links absolute HTTP and HTTPS URLs", () => {
    for (const url of ["javascript:example", " JaVaScRiPt:example ", "data:text/plain,example", "//example.org", "/relative", "https:example.org", { url: "https://example.org" }]) {
      expect(parseAiExplain({ what: "issue", learn_more: url })).toMatchObject({ what: "issue", learn_more: undefined });
    }
    for (const url of ["http://example.org/help", "https://example.org/help"]) {
      expect(parseAiExplain({ xai: { why: "cause", learn_more: url } })).toMatchObject({ learn_more: url });
    }
  });
});

describe("Agent report export options", () => {
  const report = {
    report_metadata: { task_id: "private-task", project_name: "private-project" },
    summary: { security_score: 75, agent_metrics: { tokens_used: 1234 } },
    findings: [{ id: "private-finding", title: "Keep title", severity: "low", cwe_id: "CWE-20",
      file_path: "private-path", line_start: 9, description: "Finding text\n~~~~js\nprivate-inline-code\n~~~\n~~~~\nMore text",
      code_snippet: "private-code", evidence_chain: [{ step: 1, role: "source", symbol: "private-symbol",
        file_path: "private-step-path", line_start: 12, code_snippet: "private-step-code", explanation: "Keep evidence" }],
      suggestion: "private-advice\nsecond line", fix_code: "private-patch" }],
  };

  it("preserves the full JSON by default and redacts independent options recursively", () => {
    const options = DEFAULT_EXPORT_OPTIONS;
    expect(JSON.parse(serializeReportJson(report, options))).toEqual(report);
    const withoutCode = serializeReportJson(report, { ...options, includeCodeSnippets: false });
    expect(withoutCode).not.toMatch(/private-(code|inline-code|step-code|patch)|code_snippet|fix_code/);
    expect(withoutCode).toContain("More text");
    expect(withoutCode).toContain("private-advice");
    expect(withoutCode).toContain("private-project");
    const withoutAdvice = serializeReportJson(report, { ...options, includeRemediation: false });
    expect(withoutAdvice).not.toMatch(/private-advice|private-patch/);
    expect(withoutAdvice).toContain("private-step-code");
    expect(filteredReportMarkdown(withoutAdvice)).toContain("private-project");
    const withoutMetadata = serializeReportJson(report, { ...options, includeMetadata: false });
    expect(withoutMetadata).not.toMatch(/private-(task|project|path|step-path|symbol|finding)|line_start|agent_metrics/);
    expect(withoutMetadata).toContain("private-patch");

    const redacted = serializeReportJson(report, {
      includeMetadata: false, includeCodeSnippets: false, includeRemediation: false, compactMode: true,
    });
    expect(redacted).not.toContain("\n");
    for (const output of [redacted, filteredReportMarkdown(redacted)]) {
      expect(output).not.toContain("private-");
      expect(output).toContain("Keep evidence");
      expect(output).toContain("Keep title");
      expect(output).toContain("CWE-20");
    }
  });

  it("compacts Markdown without collapsing whitespace inside code blocks", () => {
    const code = "```js\none\n\n  two\n```";
    const markdown = "# Report\n\n\n---\n\n" + code + "\n";
    expect(compactMarkdown(markdown)).toBe("# Report\n" + code + "\n");
  });
});
