import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { api } from "@/shared/config/database";
import type { Project } from "@/shared/types";
import Projects from "../Projects";

vi.mock("@/components/audit/CreateTaskDialog", () => ({ default: () => null }));
const auth = { user: { id: "owner", role: "member" }, isAdmin: false };
vi.mock("@/shared/context/AuthContext", () => ({ useAuth: () => auth }));

beforeEach(async () => {
  auth.isAdmin = false;
  auth.user.role = "member";
  await i18n.changeLanguage("en");
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function project(name: string, source_type: Project["source_type"] = "repository"): Project {
  return {
    id: name, name, source_type, is_active: true, owner_id: "owner", default_branch: "main",
    programming_languages: "[]", created_at: "2026-01-01", updated_at: "2026-01-01",
  };
}

function renderProjects() {
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Projects /></MemoryRouter>);
  return userEvent.setup();
}

it.each([
  ["owner", "Owner", true, true, true],
  ["admin", "Admin", true, true, false],
  ["member", "Member", true, false, false],
  ["viewer", "Viewer", false, false, false],
] as const)("shows only allowed actions for a project %s", async (role, badge, scan, edit, remove) => {
  const item = { ...project("Code"), owner_id: role === "owner" ? "owner" : "other",
    owner: { id: "other", full_name: "Project creator" }, current_user_role: role };
  vi.spyOn(api, "getProjectsPage").mockResolvedValue({ items: [item], total: 1 });
  renderProjects();
  expect(await screen.findByText(badge)).toBeVisible();
  expect(!!screen.queryByText("Project creator")).toBe(role !== "owner");
  expect(!!screen.queryByRole("button", { name: "Audit" })).toBe(scan);
  expect(!!screen.queryByRole("button", { name: "Edit project settings" })).toBe(edit);
  expect(!!screen.queryByRole("button", { name: /Move .*recycle bin/ })).toBe(remove);
  expect(screen.queryByRole("button", { name: "All projects" })).toBeNull();
});

it("resets pagination when switching the system administrator scope", async () => {
  auth.user.role = "admin";
  auth.isAdmin = true;
  const get = vi.spyOn(api, "getProjectsPage").mockResolvedValue({ items: [{ ...project("Shared"), owner_id: "other" }], total: 30 });
  const user = renderProjects();
  expect(await screen.findByText("SysAdmin")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Next" }));
  expect(get).toHaveBeenLastCalledWith(expect.objectContaining({ scope: "all", skip: 24 }));
  await user.click(screen.getByRole("button", { name: "My projects" }));
  expect(get).toHaveBeenLastCalledWith(expect.objectContaining({ scope: "mine", skip: 0 }));
  expect(screen.getByRole("button", { name: "My projects" })).toHaveAttribute("aria-pressed", "true");
});

it.each([
  ["https://bitbucket.org/workspace/repo.git", true],
  ["https://code.example/workspace/repo", false],
])("creates a Bitbucket project at %s", async (repositoryUrl, cloud) => {
  vi.spyOn(api, "getProjectsPage").mockResolvedValue({ items: [], total: 0 });
  const create = vi.spyOn(api, "createProject").mockResolvedValue(project("Sample"));
  const user = renderProjects();
  await user.click(screen.getByRole("button", { name: "New project" }));
  const dialog = within(screen.getByRole("dialog"));
  const platform = dialog.getByRole("combobox", { name: "Repository platform" });
  const url = dialog.getByLabelText("Repository URL");
  await user.type(url, "https://bitbucket.org.example/workspace/repo");
  expect(platform).toHaveTextContent("GitHub");
  fireEvent.change(url, { target: { value: repositoryUrl } });
  if (!cloud) {
    await user.click(platform);
    await user.click(await screen.findByRole("option", { name: "Bitbucket" }));
  }
  expect(platform).toHaveTextContent("Bitbucket");
  fireEvent.change(dialog.getByLabelText("Project name *"), { target: { value: "Sample" } });
  await user.click(dialog.getByRole("button", { name: "Create project" }));
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ repository_url: repositoryUrl, repository_type: "bitbucket" }));
});

it("recognizes Gitblit clone and summary URLs and preserves an explicit platform selection", async () => {
  vi.spyOn(api, "getProjectsPage").mockResolvedValue({ items: [], total: 0 });
  const create = vi.spyOn(api, "createProject").mockResolvedValue(project("Team repo"));
  const user = renderProjects();
  await user.click(screen.getByRole("button", { name: "New project" }));
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.change(dialog.getByLabelText("Project name *"), { target: { value: "Team repo" } });
  const url = dialog.getByLabelText("Repository URL");
  const platform = dialog.getByRole("combobox", { name: "Repository platform" });
  fireEvent.change(url, { target: { value: "https://github.com/r/app" } });
  expect(platform).toHaveTextContent("GitHub");
  const summary = "https://git.example/summary/team%2Fapp.git";
  for (const value of ["https://git.example/r/app.git", summary]) {
    fireEvent.change(url, { target: { value } });
    expect(platform).toHaveTextContent("Gitblit");
    expect(url).toHaveAttribute("placeholder", "https://gitblit.example.com/r/group/repo.git");
  }
  await user.click(platform);
  await user.click(await screen.findByRole("option", { name: "Gitea" }));
  fireEvent.change(url, { target: { value: "https://git.example/r/other.git" } });
  expect(platform).toHaveTextContent("Gitea");
  await user.click(platform);
  await user.click(await screen.findByRole("option", { name: "Gitblit" }));
  fireEvent.change(url, { target: { value: summary } });
  await user.click(dialog.getByRole("button", { name: "Create project" }));
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ repository_type: "gitblit", repository_url: summary }));
});

it("keeps the Gitblit platform when editing a saved project", async () => {
  const gitblit: Project = { ...project("Team repo"), repository_type: "gitblit",
    repository_url: "https://git.example/r/app.git" };
  vi.spyOn(api, "getProjectsPage").mockResolvedValue({ items: [gitblit], total: 1 });
  const update = vi.spyOn(api, "updateProject").mockResolvedValue(gitblit);
  const user = renderProjects();
  await user.click(await screen.findByRole("button", { name: "Edit project settings" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByRole("combobox", { name: "Repository platform" })).toHaveTextContent("Gitblit");
  const sshUrl = "ssh://reader@git.example:29418/team/app.git";
  fireEvent.change(dialog.getByLabelText("Repository URL"), { target: { value: sshUrl } });
  await user.click(dialog.getByRole("button", { name: "Save changes" }));
  expect(update).toHaveBeenCalledWith(gitblit.id, expect.objectContaining({ repository_type: "gitblit", repository_url: sshUrl }));
});

it("pages through server results, debounces searches and resets the page on each filter change", async () => {
  let finishOldPage!: () => void;
  const getPage = vi.spyOn(api, "getProjectsPage").mockImplementation(async ({ skip, search, source_type } = {}) => {
    if (source_type === "zip") return { items: [], total: 0 };
    if (search && skip) return new Promise(resolve => {
      finishOldPage = () => resolve({ items: [project("Outdated result")], total: 25 });
    });
    if (search) return { items: [{ ...project("Imported repo"), repository_url: "https://example.org/legacy" }], total: 25 };
    return { items: [project(skip ? "Older project" : "Recent project")], total: 106 };
  });
  const user = renderProjects();
  await screen.findByText("Recent project");
  expect(screen.getByText("Total projects").nextElementSibling).toHaveTextContent("106");
  const nav = within(screen.getByRole("navigation", { name: "pagination" }));
  const previous = nav.getByRole("button", { name: "Previous" });
  const next = nav.getByRole("button", { name: "Next" });
  expect(previous).toBeDisabled();
  expect(nav.getByText("Page 1 of 5")).toBeVisible();
  await user.click(next);
  await screen.findByText("Older project");
  expect(getPage).toHaveBeenLastCalledWith(expect.objectContaining({ skip: 24, limit: 24 }));
  expect(nav.getByText("Page 2 of 5")).toBeVisible();
  await user.click(previous);
  await screen.findByText("Recent project");
  await user.click(next);
  await screen.findByText("Older project");

  const input = screen.getByRole("textbox", { name: "Search projects…" });
  await user.click(input);
  fireEvent.change(input, { target: { value: "leg" } });
  fireEvent.change(input, { target: { value: "  legacy " } });
  expect(getPage).toHaveBeenCalledTimes(4);
  await screen.findByText("Imported repo");
  expect(getPage).toHaveBeenCalledTimes(5);
  expect(getPage).toHaveBeenLastCalledWith(expect.objectContaining({ skip: 0, limit: 24, search: "legacy" }));
  expect(input).toHaveFocus();
  expect(screen.getByText("Matching projects").nextElementSibling).toHaveTextContent("25");
  expect(nav.getByText("Page 1 of 2")).toBeVisible();

  await user.click(next);
  expect(getPage).toHaveBeenLastCalledWith(expect.objectContaining({ skip: 24, search: "legacy" }));
  await user.click(screen.getByRole("combobox", { name: "Project source" }));
  await user.click(await screen.findByRole("option", { name: "ZIP upload" }));
  await screen.findByText("No matches");
  expect(getPage).toHaveBeenLastCalledWith({ skip: 0, limit: 24, search: "legacy", source_type: "zip" });
  await act(async () => finishOldPage());
  expect(screen.queryByText("Outdated result")).toBeNull();
  expect(screen.getByText("Matching projects").nextElementSibling).toHaveTextContent("0");
  expect(screen.queryByRole("navigation", { name: "pagination" })).toBeNull();
});

it("refreshes the total after creating a project and returns to the last valid page after a deletion", async () => {
  const created = project("New repo");
  const oldest = project("Old repo");
  const getPage = vi.spyOn(api, "getProjectsPage")
    .mockResolvedValueOnce({ items: [oldest], total: 24 })
    .mockResolvedValueOnce({ items: [created], total: 25 })
    .mockResolvedValueOnce({ items: [oldest], total: 25 })
    .mockResolvedValueOnce({ items: [], total: 24 })
    .mockResolvedValueOnce({ items: [created], total: 24 });
  const create = vi.spyOn(api, "createProject").mockResolvedValue(created);
  const remove = vi.spyOn(api, "deleteProject").mockResolvedValue(undefined);
  const user = renderProjects();
  await screen.findByText(oldest.name);
  await user.click(screen.getByRole("button", { name: "New project" }));
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.change(dialog.getByLabelText("Project name *"), { target: { value: created.name } });
  await user.click(dialog.getByRole("button", { name: "Create project" }));
  await screen.findByText(created.name);
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ name: created.name }));
  expect(screen.getByText("Total projects").nextElementSibling).toHaveTextContent("25");
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByText(oldest.name);
  expect(screen.getByText("Page 2 of 2")).toBeVisible();
  expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  await user.click(screen.getByRole("button", { name: "Move “Old repo” to the recycle bin" }));
  await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Confirm deletion" }));
  await screen.findByText(created.name);
  expect(remove).toHaveBeenCalledWith(oldest.id);
  expect(getPage.mock.calls.map(([params]) => params?.skip)).toEqual([0, 0, 24, 24, 0]);
  expect(screen.getByText("Total projects").nextElementSibling).toHaveTextContent("24");
  expect(screen.queryByRole("navigation", { name: "pagination" })).toBeNull();
});
