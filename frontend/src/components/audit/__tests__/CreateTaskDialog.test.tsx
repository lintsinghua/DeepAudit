import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { api } from "@/shared/config/database";
import { apiClient } from "@/shared/api/serverClient";
import type { Project } from "@/shared/types";
import * as zip from "@/shared/utils/zipStorage";
import CreateTaskDialog from "../CreateTaskDialog";

vi.mock("@/shared/context/AuthContext", () => ({ useAuth: () => ({ user: { id: "user", role: "member" } }) }));

function project(id: string, source_type: Project["source_type"]): Project {
  return { id, name: id, source_type, default_branch: "main", owner_id: "user", is_active: true,
    programming_languages: "[]", created_at: "", updated_at: "", repository_url: "https://example.org/repo" };
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
  vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [], total: 0 } });
});
afterEach(() => vi.restoreAllMocks());

function openDialog(projects: Project[], preselectedProjectId?: string) {
  vi.spyOn(api, "getAllProjects").mockResolvedValue(projects);
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <CreateTaskDialog open onOpenChange={vi.fn()} onTaskCreated={vi.fn()} preselectedProjectId={preselectedProjectId} />
  </MemoryRouter>);
  return userEvent.setup();
}

it.each([true, false])("blocks viewer preselection and restricts ZIP replacement for members (stored=%s)", async has_file => {
  const lookup = vi.spyOn(zip, "getZipFileInfo").mockResolvedValue({ has_file, original_filename: "source.zip" });
  const upload = vi.spyOn(api, "uploadProjectZip");
  const user = openDialog([
    { ...project("Read only", "zip"), current_user_role: "viewer" },
    { ...project("Shared", "zip"), current_user_role: "member" },
  ], "Read only");
  await screen.findByText("Shared");
  expect(screen.queryByText("Read only")).toBeNull();
  expect(lookup).not.toHaveBeenCalled();
  expect(screen.getByRole("button", { name: "Start Agent Audit" })).toBeDisabled();
  await user.click(screen.getByText("Shared"));
  expect(await screen.findByText(i18n.t(has_file ? "projects:zipReadOnly" : "projects:zipUnavailable"))).toBeVisible();
  expect(document.querySelector('input[type="file"]')).toBeNull();
  expect(screen.queryByText("Upload new file")).toBeNull();
  expect((screen.getByRole("button", { name: "Start Agent Audit" }) as HTMLButtonElement).disabled).toBe(!has_file);
  if (has_file) {
    const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: { task_id: "task" } });
    await user.click(screen.getByText(i18n.t("agent:quickAudit")));
    await user.click(screen.getByRole("button", { name: i18n.t("audit:startQuickScan") }));
    expect(post).toHaveBeenCalledWith("/scan/scan-stored-zip", expect.any(Object), { params: { project_id: "Shared" } });
  }
  expect(upload).not.toHaveBeenCalled();
});

it("ignores an older branch response and clears confirmed files when the branch changes", async () => {
  let finishFirst!: () => void;
  vi.spyOn(api, "getProjectBranches").mockImplementationOnce(() => new Promise(resolve => {
    finishFirst = () => resolve({ branches: ["outdated"], default_branch: "outdated" });
  })).mockResolvedValue({ branches: ["current", "release"], default_branch: "current" });
  vi.spyOn(api, "getProjectFiles").mockResolvedValue([{ path: "only-on-current.ts", size: 1 }]);
  const user = openDialog([project("First repo", "repository"), project("Second repo", "repository")]);
  await user.click(await screen.findByText("First repo"));
  expect(screen.getByRole("button", { name: "Start Agent Audit" })).toBeDisabled();
  await user.click(screen.getByText("Second repo"));
  await screen.findByText("current");
  await act(async () => finishFirst());
  expect(screen.getByText("current").closest("button")).toBeEnabled();
  await user.click(screen.getByRole("button", { name: "Advanced options" }));
  await user.click(screen.getByRole("button", { name: "Select files" }));
  await user.click(await screen.findByRole("button", { name: /Confirm selection \(1/ }));
  expect(screen.getByText("1 files selected")).toBeVisible();
  await user.click(screen.getByText("current"));
  await user.click(screen.getByText("release"));
  expect(screen.getByText("All files")).toBeVisible();
});

it("discards a pending archive and ignores ZIP lookups for a previous project", async () => {
  let finishFirst!: () => void;
  vi.spyOn(zip, "getZipFileInfo").mockImplementationOnce(() => new Promise(resolve => {
    finishFirst = () => resolve({ has_file: true, original_filename: "old.zip" });
  })).mockResolvedValue({ has_file: false });
  const upload = vi.spyOn(api, "uploadProjectZip");
  const user = openDialog([project("First ZIP", "zip"), project("Second ZIP", "zip")]);
  await user.click(await screen.findByText("First ZIP"));
  await user.click(screen.getByText("Second ZIP"));
  await act(async () => finishFirst());
  const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
  await user.upload(input, new File(["zip"], "second.zip", { type: "application/zip" }));
  expect(screen.getByRole("button", { name: "Start Agent Audit" })).toBeEnabled();
  await user.click(screen.getByText("First ZIP"));
  await waitFor(() => expect(document.querySelector<HTMLInputElement>('input[type="file"]')?.value).toBe(""));
  expect(screen.queryByText(/second\.zip|old\.zip/)).toBeNull();
  expect(screen.getByRole("button", { name: "Start Agent Audit" })).toBeDisabled();
  expect(upload).not.toHaveBeenCalled();
});
