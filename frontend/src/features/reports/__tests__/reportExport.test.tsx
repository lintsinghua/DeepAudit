import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { toast } from "sonner";
import ExportReportDialog from "@/components/reports/ExportReportDialog";
import i18n from "@/i18n";
import { apiClient } from "@/shared/api/serverClient";
import type { AuditIssue, AuditTask } from "@/shared/types";
import * as reports from "../services/reportExport";

const task: AuditTask = {
  id: "12345678-example", project_id: "project", task_type: "repository", status: "completed",
  scan_config: "{}", exclude_patterns: "[]", quality_score: 85.5, scanned_files: 1,
  total_files: 1, total_lines: 42, issues_count: 1, created_by: "owner", created_at: "2026-12-03",
};
const issues: AuditIssue[] = [{
  id: "issue", task_id: task.id, file_path: "example.py", title: "Example issue",
  issue_type: "bug", severity: "medium", status: "open", created_at: task.created_at,
}];

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("exports the selected Markdown format from the task dialog", async () => {
  const exportMarkdown = vi.spyOn(reports, "exportToMarkdown").mockResolvedValue();
  const success = vi.spyOn(toast, "success").mockReturnValue("toast");
  const onOpenChange = vi.fn();
  const user = userEvent.setup();
  render(<ExportReportDialog open onOpenChange={onOpenChange} task={task} issues={issues} />);

  expect(screen.getByRole("radio", { name: /^PDF/ })).toBeChecked();
  const markdown = screen.getByRole("radio", { name: /^Markdown 格式/ });
  await user.click(markdown);
  expect(markdown).toBeChecked();
  await user.click(screen.getByRole("button", { name: "导出报告" }));
  expect(exportMarkdown).toHaveBeenCalledWith(task, issues);
  expect(success).toHaveBeenCalledWith("Markdown 报告已导出");
  expect(onOpenChange).toHaveBeenCalledWith(false);
});

it("downloads the server's Markdown blob under the timestamped task filename", async () => {
  const importedTask = { ...task, id: "12345678-#example" };
  const blob = new Blob(["# 审计报告\n"], { type: "text/markdown; charset=utf-8" });
  const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: blob });
  const create = vi.fn(() => "blob:report");
  const revoke = vi.fn();
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = create;
    static revokeObjectURL = revoke;
  });
  vi.spyOn(Date, "now").mockReturnValue(1700000000000);
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    expect(this.href).toBe("blob:report");
    expect(this.download).toBe("audit-report-12345678-1700000000000.md");
  });

  vi.stubGlobal("localStorage", { setItem: vi.fn() });
  const previous = i18n.language;
  try {
    await i18n.changeLanguage("en");
    await reports.exportToMarkdown(importedTask, []);
  } finally {
    await i18n.changeLanguage(previous);
  }
  expect(get).toHaveBeenCalledWith("/tasks/12345678-%23example/report/markdown", { params: { locale: "en-US" }, responseType: "blob" });
  expect(create).toHaveBeenCalledWith(blob);
  expect(click).toHaveBeenCalledOnce();
  expect(revoke).toHaveBeenCalledWith("blob:report");
});

it("propagates a failed export without starting a download", async () => {
  vi.spyOn(apiClient, "get").mockRejectedValue(new Error("Forbidden"));
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click");
  await expect(reports.exportToMarkdown(task, issues)).rejects.toThrow("Forbidden");
  expect(click).not.toHaveBeenCalled();
});
