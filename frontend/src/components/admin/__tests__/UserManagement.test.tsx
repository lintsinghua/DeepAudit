import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { toast } from "sonner";
import i18n from "@/i18n";
import { apiClient } from "@/shared/api/serverClient";
import type { UserRecord } from "@/shared/types";
import { UserManagement } from "../UserManagement";

const me: UserRecord = {
  id: "admin-id", email: "admin@example.org", full_name: "Admin One", role: "admin", is_active: true,
  is_superuser: true, created_at: "2026-01-01", updated_at: "2026-01-01",
};
const member: UserRecord = {
  ...me, id: "member", role: "member", is_superuser: false, full_name: "Team Member",
  email: "member@example.org", phone: "555-1234",
};
const disabled = { ...member, id: "inactive", full_name: "Offline", email: "disabled@example.org", is_active: false };
const auth = { user: me, refreshUser: vi.fn().mockResolvedValue(undefined), logout: vi.fn() };
vi.mock("@/shared/context/AuthContext", () => ({ useAuth: () => auth }));

let rows: UserRecord[];
beforeEach(async () => {
  await i18n.changeLanguage("en");
  rows = [me, member, disabled];
  vi.spyOn(apiClient, "get").mockImplementation(async (_path, config) => {
    const { search, role, is_active, skip = 0, limit } = config?.params;
    const matches = rows.filter(row =>
      (!search || row.email.includes(search)) && (!role || row.role === role) &&
      (is_active === undefined || row.is_active === is_active));
    return { data: { users: matches.slice(skip, skip + limit), skip, limit, total: matches.length } };
  });
});

afterEach(() => { vi.restoreAllMocks(); vi.clearAllMocks(); });

async function open() {
  const user = userEvent.setup();
  render(<UserManagement />);
  await screen.findByText(member.email);
  return user;
}

function row(email: string) {
  return within(screen.getByText(email).closest("tr")!);
}

async function choose(container: ReturnType<typeof within>, name: string, option: string) {
  fireEvent.keyDown(container.getByRole("combobox", { name }), { key: "ArrowDown" });
  fireEvent.click(await screen.findByRole("option", { name: option }));
}

it("pages, filters by role and status, debounces searches and keeps summary counts global", async () => {
  rows.push(...Array.from({ length: 18 }, (_, i) => ({
    ...member, id: String(i), full_name: "Test " + i, email: `test${i}@example.org`,
  })));
  const user = await open();
  expect(screen.getByText("Total users").nextElementSibling).toHaveTextContent("21");
  expect(screen.getByText("Admins").nextElementSibling).toHaveTextContent("1");
  expect(screen.getByText("Disabled users").nextElementSibling).toHaveTextContent("1");
  expect(row(member.email).getByText("555-1234")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Next" }));
  expect(await screen.findByText("test17@example.org")).toBeVisible();
  expect(apiClient.get).toHaveBeenLastCalledWith("/users/", { params: expect.objectContaining({ skip: 20, limit: 20 }) });
  await choose(screen, "Role", "Member");
  await choose(screen, "Status", "Disabled");
  await user.type(screen.getByRole("searchbox"), " disabled@");
  expect(await screen.findByText(disabled.email)).toBeVisible();
  expect(apiClient.get).toHaveBeenLastCalledWith("/users/", {
    params: { search: "disabled@", role: "member", is_active: false, skip: 0, limit: 20 },
  });
  expect(screen.queryByText(me.email)).toBeNull();
  expect(screen.getByText("Total users").nextElementSibling).toHaveTextContent("21");
});

it("validates password length in characters and UTF-8 bytes before creating an inactive admin", async () => {
  const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: me });
  const user = await open();
  await user.click(screen.getByRole("button", { name: "Create user" }));
  const dialog = within(screen.getByRole("dialog"));
  await user.type(dialog.getByLabelText("Name"), "New User");
  await user.type(dialog.getByLabelText("Email"), "new@example.org");
  await user.type(dialog.getByLabelText("Phone (optional)"), "123456");
  await choose(dialog, "Role", "Administrator");
  await user.click(dialog.getByRole("switch", { name: "Active" }));
  const password = dialog.getByLabelText("Password");
  const submit = dialog.getByRole("button", { name: "Create user" });
  for (const invalid of ["short", "  12345  ", "中".repeat(25)]) {
    fireEvent.change(password, { target: { value: invalid } });
    await user.click(submit);
    expect(dialog.getByRole("alert")).toHaveTextContent("72 UTF-8 bytes");
    expect(post).not.toHaveBeenCalled();
  }
  fireEvent.change(password, { target: { value: "中".repeat(24) } });
  await user.click(submit);
  expect(post).toHaveBeenCalledWith("/users/", {
    full_name: "New User", email: "new@example.org", phone: "123456", role: "admin", is_active: false, password: "中".repeat(24),
  });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("protects the current administrator and refreshes the signed-in profile after an edit", async () => {
  const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: me });
  const user = await open();
  expect(row(me.email).getByRole("button", { name: "Disable account" })).toBeDisabled();
  expect(row(me.email).getByRole("button", { name: "Delete user" })).toBeDisabled();
  await user.click(row(me.email).getByRole("button", { name: "Edit user" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByRole("combobox", { name: "Role" })).toBeDisabled();
  expect(dialog.getByText(/own administrator role/)).toBeVisible();
  await user.type(dialog.getByLabelText("Name"), " Jr");
  await user.click(dialog.getByRole("button", { name: "Save changes" }));
  expect(put).toHaveBeenCalledWith("/users/admin-id", { full_name: "Admin One Jr", email: me.email, phone: "" });
  expect(auth.refreshUser).toHaveBeenCalledOnce();
});

it("updates a profile and role without changing the password or activation state", async () => {
  const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: member });
  const user = await open();
  await user.click(row(member.email).getByRole("button", { name: "Edit user" }));
  const dialog = within(screen.getByRole("dialog"));
  await choose(dialog, "Role", "Administrator");
  await user.clear(dialog.getByLabelText("Phone (optional)"));
  fireEvent.change(dialog.getByLabelText("Email"), { target: { value: "new@example.org" } });
  await user.click(dialog.getByRole("button", { name: "Save changes" }));
  expect(put).toHaveBeenCalledWith("/users/member", {
    full_name: member.full_name, email: "new@example.org", phone: "", role: "admin",
  });
});

it("requires matching passwords, sends just the new password and reports success", async () => {
  const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: member });
  const success = vi.spyOn(toast, "success");
  const user = await open();
  await user.click(row(member.email).getByRole("button", { name: "Reset password" }));
  const dialog = within(screen.getByRole("dialog"));
  await user.type(dialog.getByLabelText("New password"), "secret123");
  await user.type(dialog.getByLabelText("Confirm password"), "secret12");
  const submit = dialog.getByRole("button", { name: "Reset password" });
  await user.click(submit);
  expect(dialog.getByRole("alert")).toHaveTextContent("Passwords do not match");
  expect(put).not.toHaveBeenCalled();
  await user.type(dialog.getByLabelText("Confirm password"), "3");
  await user.click(submit);
  expect(put).toHaveBeenCalledWith("/users/member", { password: "secret123" });
  expect(success).toHaveBeenCalledWith("Password updated");
});

it.each([[member, "Disable account"], [disabled, "Enable account"]] as const)("confirms status changes for %o", async (target, label) => {
  const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: target });
  const user = await open();
  await user.click(row(target.email).getByRole("button", { name: label }));
  const dialog = within(screen.getByRole("alertdialog"));
  expect(post).not.toHaveBeenCalled();
  if (target.is_active) expect(dialog.getByText(/all devices/)).toBeVisible();
  await user.click(dialog.getByRole("button", { name: label }));
  expect(post).toHaveBeenCalledWith(`/users/${target.id}/toggle-status`);
});

it("keeps deletion open on conflict, excludes inactive users and the target, then transfers ownership", async () => {
  const remove = vi.spyOn(apiClient, "delete").mockRejectedValueOnce({ response: { status: 409 } })
    .mockResolvedValueOnce({ data: { message: "deleted" } });
  const user = await open();
  await user.click(row(member.email).getByRole("button", { name: "Delete user" }));
  const dialog = within(screen.getByRole("dialog"));
  await user.click(dialog.getByRole("button", { name: "Confirm deletion" }));
  expect(remove.mock.calls[0]).toEqual(["/users/member"]);
  expect(await dialog.findByRole("alert")).toHaveTextContent("owns projects or tasks");
  const confirm = dialog.getByRole("button", { name: "Transfer and delete user" });
  expect(confirm).toBeDisabled();
  await user.click(dialog.getByRole("combobox", { name: "Choose a new owner" }));
  expect(screen.getAllByRole("option")).toHaveLength(1);
  await user.click(screen.getByRole("option", { name: /admin@example.org/ }));
  await user.click(confirm);
  expect(remove).toHaveBeenLastCalledWith("/users/member", { params: { reassign_to: me.id } });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("switches to disabling instead of retrying DELETE on a conflict", async () => {
  const remove = vi.spyOn(apiClient, "delete").mockRejectedValue({ response: { status: 409 } });
  const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: member });
  const user = await open();
  await user.click(row(member.email).getByRole("button", { name: "Delete user" }));
  await user.click(screen.getByRole("button", { name: "Confirm deletion" }));
  await user.click(await screen.findByRole("button", { name: "Disable instead" }));
  await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Disable account" }));
  expect(post).toHaveBeenCalledWith("/users/member/toggle-status");
  expect(remove).toHaveBeenCalledOnce();
});

it("keeps backend protection errors visible and leaves the dialog open for correction", async () => {
  vi.spyOn(apiClient, "delete").mockRejectedValue({ response: { status: 400, data: { detail: "Last active administrator" } } });
  const error = vi.spyOn(toast, "error");
  const user = await open();
  await user.click(row(member.email).getByRole("button", { name: "Delete user" }));
  await user.click(screen.getByRole("button", { name: "Confirm deletion" }));
  await waitFor(() => expect(error).toHaveBeenCalledWith("Last active administrator"));
  expect(screen.getByRole("dialog")).toBeVisible();
  expect(screen.queryByText("Disable instead")).toBeNull();
});
