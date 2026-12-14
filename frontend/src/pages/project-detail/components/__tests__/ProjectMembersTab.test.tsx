import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { apiClient } from "@/shared/api/serverClient";
import type { Project, ProjectMember, ProjectRole } from "@/shared/types";
import { ProjectMembersTab } from "../ProjectMembersTab";

vi.mock("@/shared/context/AuthContext", () => ({ useAuth: () => ({ user: { id: "actor", role: "member" } }) }));

const project: Project = {
  id: "code", name: "Project", is_active: true, source_type: "repository", owner_id: "owner", default_branch: "main",
  owner: { id: "owner", full_name: "Owner Name", email: "owner@example.org" },
  programming_languages: "[]", created_at: "2026-01-01", updated_at: "2026-01-01",
};
const admin: ProjectMember = {
  id: "admin-row", project_id: "code", user_id: "admin", role: "admin",
  joined_at: "2026-01-02", created_at: "2026-01-02", user: { id: "admin", full_name: "Manager", email: "admin@example.org" },
};
const member: ProjectMember = {
  ...admin, id: "member-row", user_id: "member", role: "member",
  user: { id: "member", full_name: "Colleague", email: "member@example.org" },
};
const candidate = { id: "new", email: "new@example.org", full_name: "New User" };
const membersPath = "/projects/code/members";
const candidatesPath = "/projects/code/member-candidates";

beforeEach(async () => {
  await i18n.changeLanguage("en");
  vi.spyOn(apiClient, "get").mockImplementation(async path => ({ data: path === candidatesPath ? [candidate] : [admin, member] }));
});
afterEach(() => vi.restoreAllMocks());

async function open(role: ProjectRole) {
  render(<ProjectMembersTab project={{ ...project, current_user_role: role }} />);
  await screen.findByText(member.user!.email!);
  expect(apiClient.get).toHaveBeenCalledWith(membersPath);
  return userEvent.setup();
}

it.each(["member", "viewer"] as const)("shows the owner first and no mutations for %s", async role => {
  await open(role);
  const rows = screen.getAllByRole("listitem");
  expect(rows).toHaveLength(3);
  expect(rows[0]).toHaveTextContent("Owner Name");
  expect(within(rows[0]).getByText("Owner")).toBeVisible();
  expect(rows[2]).toHaveTextContent("Joined 1/2/2026");
  expect(screen.queryByRole("combobox")).toBeNull();
  expect(screen.queryByRole("button")).toBeNull();
});

it.each(["owner", "system_admin"] as const)("lets the %s add an admin from candidate search", async role => {
  const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: admin });
  const user = await open(role);
  expect(within(screen.getAllByRole("listitem")[0]).queryByRole("button")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Add member" }));
  const dialog = within(screen.getByRole("dialog"));
  const query = dialog.getByRole("textbox");
  await user.type(query, "N");
  expect(apiClient.get).toHaveBeenCalledOnce();
  await user.type(query, "ew");
  await user.click(await dialog.findByRole("button", { name: /New User/ }));
  expect(apiClient.get).toHaveBeenLastCalledWith(candidatesPath, { params: { q: "New", limit: 10 } });
  await user.click(dialog.getByRole("combobox"));
  await user.click(screen.getByRole("option", { name: "Admin" }));
  await user.click(dialog.getByRole("button", { name: "Add member" }));
  expect(post).toHaveBeenCalledWith(membersPath, { user_id: candidate.id, role: "admin" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("allows a direct email and clears a previously selected candidate when typing", async () => {
  const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: member });
  const user = await open("admin");
  await user.click(screen.getByRole("button", { name: "Add member" }));
  const dialog = within(screen.getByRole("dialog"));
  const query = dialog.getByRole("textbox");
  const add = dialog.getByRole("button", { name: "Add member" });
  fireEvent.change(query, { target: { value: "New" } });
  expect(add).toBeDisabled();
  await user.click(await dialog.findByRole("button", { name: /New User/ }));
  fireEvent.change(query, { target: { value: "  other@example.org " } });
  await user.click(dialog.getByRole("combobox"));
  expect(screen.queryByRole("option", { name: "Admin" })).toBeNull();
  await user.click(screen.getByRole("option", { name: "Viewer" }));
  await user.click(add);
  expect(post).toHaveBeenCalledWith(membersPath, { email: "other@example.org", role: "viewer" });
});

it("prevents project admins from modifying peer admins or promoting a member", async () => {
  const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: { ...member, role: "viewer" } });
  const user = await open("admin");
  const rows = screen.getAllByRole("listitem");
  expect(within(rows[1]).getByText("Admin")).toBeVisible();
  expect(within(rows[1]).queryByRole("combobox")).toBeNull();
  expect(within(rows[1]).queryByRole("button")).toBeNull();
  await user.click(within(rows[2]).getByRole("combobox"));
  expect(screen.getAllByRole("option").map(option => option.textContent)).toEqual(["Member", "Viewer"]);
  await user.click(screen.getByRole("option", { name: "Viewer" }));
  expect(put).toHaveBeenCalledWith(membersPath + "/member-row", { role: "viewer" });
  await waitFor(() => expect(apiClient.get).toHaveBeenCalledTimes(2));
});

it("requires confirmation before removing an admin by membership ID", async () => {
  const remove = vi.spyOn(apiClient, "delete").mockResolvedValue({ data: { message: "removed" } });
  const user = await open("owner");
  await user.click(screen.getByRole("button", { name: "Remove member admin@example.org" }));
  expect(remove).not.toHaveBeenCalled();
  const dialog = within(screen.getByRole("alertdialog"));
  expect(dialog.getByText(/admin@example.org/)).toBeVisible();
  await user.click(dialog.getByRole("button", { name: "Remove member" }));
  expect(remove).toHaveBeenCalledWith(membersPath + "/admin-row");
  expect(screen.queryByRole("alertdialog")).toBeNull();
});
