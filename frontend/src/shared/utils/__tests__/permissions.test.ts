import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "@/shared/api/database";
import type { Project } from "@/shared/types";
import { getProjectCapabilities, getProjectRole, useTaskPermissions } from "../permissions";

const user = { id: "me", role: "member" };
const project: Project = {
  id: "shared", name: "Code", source_type: "zip", default_branch: "main", owner_id: "other",
  programming_languages: "[]", is_active: true, created_at: "", updated_at: "",
};

afterEach(() => vi.restoreAllMocks());

it("uses legacy ownership and system roles only when there is no explicit role", () => {
  const admin = { ...user, role: "admin" };
  expect(getProjectRole(project, user)).toBeNull();
  expect(getProjectRole(project, admin)).toBe("system_admin");
  expect(getProjectRole({ ...project, owner_id: user.id }, admin)).toBe("owner");
  expect(getProjectCapabilities({ ...project, current_user_role: "viewer" }, admin).can_scan).toBe(false);
  expect(Object.values(getProjectCapabilities(project, user)).some(Boolean)).toBe(false);
  expect(Object.values(getProjectCapabilities(null, admin)).some(Boolean)).toBe(false);
});

it("honors independent flags even for a project owner and does not refetch an embedded capability set", () => {
  const fetchProject = vi.spyOn(api, "getProjectById");
  const owned = { ...project, owner_id: user.id };
  const capabilities = {
    ...getProjectCapabilities(owned, user), can_scan: false, can_manage_tasks: false, can_manage_source: false,
  };
  const embedded = { ...owned, capabilities };
  expect(getProjectCapabilities(embedded, user)).toBe(capabilities);
  const { result } = renderHook(() => useTaskPermissions({ project_id: embedded.id, project: embedded, created_by: user.id }, user));
  expect(result.current).toEqual({ canCancel: false, canScan: false, canTriage: true });
  expect(fetchProject).not.toHaveBeenCalled();
});

it("ignores late project lookups after switching tasks and avoids reloading rights on each poll", async () => {
  let finish!: () => void;
  const get = vi.spyOn(api, "getProjectById").mockImplementationOnce(() => new Promise(resolve => {
    finish = () => resolve({ ...project, current_user_role: "owner" });
  })).mockResolvedValue({ ...project, id: "second", current_user_role: "member" });
  const { result, rerender } = renderHook(({ project_id, created_by }) => useTaskPermissions({ project_id, created_by }, user),
    { initialProps: { project_id: project.id, created_by: user.id } });
  expect(result.current.canCancel).toBe(false);
  rerender({ project_id: "second", created_by: "other" });
  await waitFor(() => expect(result.current.canScan).toBe(true));
  await act(async () => finish());
  expect(result.current.canCancel).toBe(false);
  rerender({ project_id: "second", created_by: user.id });
  expect(result.current.canCancel).toBe(true);
  expect(get).toHaveBeenCalledTimes(2);
});
