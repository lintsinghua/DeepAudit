import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { api } from "@/shared/api/database";
import { apiClient } from "@/shared/api/serverClient";
import * as agents from "@/shared/api/agentTasks";
import type { AuditTask, Project } from "@/shared/types";
import { getProjectCapabilities } from "@/shared/utils/permissions";
import ProjectDetail from "../ProjectDetail";

vi.mock("@/shared/context/AuthContext", () => ({ useAuth: () => ({ user: { id: "me", role: "member" } }) }));
vi.mock("@/components/audit/CreateTaskDialog", () => ({ default: () => null }));
vi.mock("@/components/audit/TerminalProgressDialog", () => ({ default: () => null }));

const project: Project = {
  id: "p", name: "Example", owner_id: "owner", owner: { id: "owner", full_name: "Alex" },
  source_type: "repository", default_branch: "main", programming_languages: "[]", is_active: true,
  created_at: "2026-01-01", updated_at: "2026-01-01",
};
const task: AuditTask = {
  id: "task", project_id: "p", task_type: "repository", status: "completed", created_by: "me",
  exclude_patterns: "[]", scan_config: "{}", total_files: 2, scanned_files: 2, total_lines: 20,
  issues_count: 1, quality_score: 90, created_at: "2026-01-02",
};

beforeEach(async () => {
  await i18n.changeLanguage("en");
  vi.spyOn(api, "getAuditTasks").mockResolvedValue([task]);
  vi.spyOn(agents, "getAgentTasks").mockResolvedValue([]);
  vi.spyOn(apiClient, "get").mockImplementation(async path => ({ data: path === "/projects/p/members" ? [] : [
    { id: "issue", task_id: "task", title: "Issue 1", status: "open", severity: "medium", created_at: task.created_at },
  ] }));
});
afterEach(() => vi.restoreAllMocks());

async function open(data: Project) {
  vi.spyOn(api, "getProjectById").mockResolvedValue(data);
  render(<MemoryRouter initialEntries={["/projects/p"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <Routes><Route path="/projects/:id" element={<ProjectDetail />} /></Routes>
  </MemoryRouter>);
  await screen.findByRole("heading", { name: "Example" });
  return userEvent.setup();
}

it.each([
  ["viewer", false, false], ["member", true, false], ["admin", true, true], ["owner", true, true],
] as const)("applies project %s rights across tabs and the header", async (role, contributor, manager) => {
  const user = await open({ ...project, current_user_role: role });
  expect(!!screen.queryByRole("button", { name: "Start audit" })).toBe(contributor);
  expect(!!screen.queryByRole("button", { name: "Edit" })).toBe(manager);
  expect(!!screen.queryByRole("tab", { name: "Project settings" })).toBe(manager);
  expect(screen.getAllByRole("tab")).toHaveLength(manager ? 5 : 4);
  expect(screen.getByRole("tablist")).toHaveClass(manager ? "grid-cols-5" : "grid-cols-4");

  await user.click(screen.getByRole("tab", { name: "Members" }));
  expect(screen.getByText("Alex")).toBeVisible();
  expect(!!screen.queryByRole("button", { name: "Add member" })).toBe(manager);
  await user.click(screen.getByRole("tab", { name: "Audit Tasks" }));
  expect(!!screen.queryByRole("button", { name: "New task" })).toBe(contributor);
  await user.click(screen.getByRole("tab", { name: "Issue management" }));
  expect(await screen.findByText("Issue 1")).toBeVisible();
  expect(!!screen.queryByRole("button", { name: "Pending" })).toBe(contributor);
  expect(screen.getByText("Pending")).toBeVisible();
});

it("uses explicit capabilities over role and removes the empty-state create action", async () => {
  vi.mocked(api.getAuditTasks).mockResolvedValue([]);
  const capabilities = getProjectCapabilities({ ...project, current_user_role: "viewer" }, null);
  const user = await open({ ...project, current_user_role: "owner", capabilities });
  expect(screen.queryByRole("button", { name: "Start audit" })).toBeNull();
  await user.click(screen.getByRole("tab", { name: "Audit Tasks" }));
  expect(screen.getByText("No audit tasks yet")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Create task" })).toBeNull();
});

it("returns to overview when refreshing settings removes edit permission", async () => {
  const user = await open({ ...project, current_user_role: "owner" });
  await user.click(screen.getByRole("tab", { name: "Project settings" }));
  expect(screen.getByLabelText("Project name *")).toHaveValue(project.name);
  vi.spyOn(api, "updateProject").mockResolvedValue(project);
  vi.mocked(api.getProjectById).mockResolvedValue({ ...project, current_user_role: "member" });
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await waitFor(() => expect(screen.getByRole("tab", { name: "Project overview" })).toHaveAttribute("aria-selected", "true"));
  expect(screen.queryByRole("tab", { name: "Project settings" })).toBeNull();
});
