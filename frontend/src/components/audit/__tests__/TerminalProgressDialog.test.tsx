import { readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { apiClient } from "@/shared/api/serverClient";
import { version } from "../../../../package.json";
import TerminalProgressDialog from "../TerminalProgressDialog";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const completedTask = { status: "completed", scanned_files: 1, total_files: 1, total_lines: 8, issues_count: 0, quality_score: 100 };

it("uses the package version and updates the terminal badge, icon and log from the fetched ZIP task", async () => {
  const get = vi.spyOn(apiClient, "get").mockResolvedValue({
    data: { ...completedTask, task_type: "zip_upload", project: { source_type: "repository" } },
  });
  render(<TerminalProgressDialog open onOpenChange={vi.fn()} taskId="task-zip" taskType="repository" />);
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByText(`v${version}`)).toBeVisible();
  expect(within(dialog).getByText("TYPE: REPO_AUDIT")).toBeVisible();
  const badge = await within(dialog).findByText("ZIP");
  expect(get).toHaveBeenCalledWith("/tasks/task-zip");
  expect(badge.parentElement?.querySelector(".lucide-hard-drive")).toBeInTheDocument();
  expect(within(dialog).getByText("TYPE: ZIP_AUDIT")).toBeVisible();
  expect(within(dialog).queryByText("TYPE: REPO_AUDIT")).toBeNull();
  expect(dialog.querySelector('[class*="dark:cyber-"]')).toBeNull();
  expect(dialog.querySelector('[class~="dark:bg-[#0a0d14]/95"]')).toBeInTheDocument();
});

it.each([
  { task: { task_type: "repository", project: { source_type: "zip" } }, fallback: "repository", badge: "ZIP" },
  { task: { task_type: "repository" }, fallback: "zip", badge: "REPOSITORY" },
  { task: { project: { source_type: "repository" } }, fallback: "zip", badge: "REPOSITORY" },
  { task: { task_type: "instant" }, fallback: "zip", badge: "ZIP" },
] as const)("resolves $task with the $fallback fallback to $badge", async ({ task, fallback, badge }) => {
  vi.spyOn(apiClient, "get").mockResolvedValue({ data: { ...completedTask, ...task } });
  render(<TerminalProgressDialog open onOpenChange={vi.fn()} taskId="task" taskType={fallback} />);
  await screen.findByText("TASK COMPLETED");
  expect(screen.getByText(badge)).toBeVisible();
  expect(screen.getByText(badge === "ZIP" ? "TYPE: ZIP_AUDIT" : "TYPE: REPO_AUDIT")).toBeVisible();
});

it("keeps a late response from replacing a newer task's type and logs", async () => {
  let finishFirst!: () => void;
  const get = vi.spyOn(apiClient, "get").mockImplementationOnce(() => new Promise(resolve => {
    finishFirst = () => resolve({ data: { ...completedTask, task_type: "repository" } });
  })).mockResolvedValue({ data: { ...completedTask, task_type: "zip_upload" } });
  const props = { open: true, onOpenChange: vi.fn(), taskType: "repository" as const };
  const { rerender } = render(<TerminalProgressDialog {...props} taskId="first" />);
  await waitFor(() => expect(get).toHaveBeenCalledWith("/tasks/first"));
  rerender(<TerminalProgressDialog {...props} taskId="second" />);
  await screen.findByText("ZIP");
  await act(async () => finishFirst());
  expect(screen.getByText("TYPE: ZIP_AUDIT")).toBeVisible();
  expect(screen.queryByText("TASK_ID: first")).toBeNull();
  expect(screen.queryByText("REPOSITORY")).toBeNull();
});

it("keeps unsupported Tailwind variants out of frontend TypeScript sources", () => {
  const src = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
  const unsupportedVariant = /\bdark:cyber-[\w-]+\/\d+|\baria-invalid(?=:)/;
  const violations = readdirSync(src, { recursive: true, encoding: "utf8" })
    .filter(file => /\.tsx?$/.test(file))
    .flatMap(file => {
      const match = readFileSync(join(src, file), "utf8").match(unsupportedVariant);
      return match ? [`${file}: ${match[0]}`] : [];
    });
  expect(violations).toEqual([]);
});
