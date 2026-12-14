import { useEffect, useState } from "react";
import { api } from "@/shared/api/database";
import { PROJECT_ROLES, USER_ROLES } from "@/shared/constants";
import type { Project, ProjectCapabilities, ProjectRole } from "@/shared/types";

type Actor = { id: string; role: string } | null | undefined;

export function isAdmin(user: Actor) {
  return user?.role === USER_ROLES.ADMIN;
}

export const projectRoleLabels: Record<ProjectRole, string> = {
  owner: "projects:owner",
  system_admin: "projects:roleSystemAdmin",
  admin: "projects:roleAdmin",
  member: "auth:member",
  viewer: "projects:roleViewer",
};

export function getProjectRole(project: Project, user: Actor): ProjectRole | null {
  if (project.current_user_role) return project.current_user_role;
  if (user && project.owner_id === user.id) return PROJECT_ROLES.OWNER;
  return isAdmin(user) ? "system_admin" : null;
}

export function getProjectCapabilities(project: Project | null | undefined, user: Actor): ProjectCapabilities {
  if (project?.capabilities) return project.capabilities;
  const role = project && getProjectRole(project, user);
  const owner = role === PROJECT_ROLES.OWNER || role === "system_admin";
  const manager = owner || role === PROJECT_ROLES.ADMIN;
  const contributor = manager || role === PROJECT_ROLES.MEMBER;
  return {
    can_view: contributor || role === PROJECT_ROLES.VIEWER,
    can_scan: contributor,
    can_triage: contributor,
    can_manage_source: manager,
    can_manage_tasks: manager,
    can_edit: manager,
    can_manage_members: manager,
    can_delete: owner,
  };
}

type Task = { project_id: string; project?: Project; created_by?: string | null };

// Task summaries may omit the project or include only its name. Fetch once per project, not on every poll.
export function useTaskPermissions(task: Task | null | undefined, user: Actor) {
  const [loaded, setLoaded] = useState<Project | null>(null);
  const projectId = task?.project?.capabilities ? undefined : task?.project_id;
  useEffect(() => {
    setLoaded(null);
    if (!projectId) return;
    let active = true;
    void api.getProjectById(projectId).then(project => {
      if (active) setLoaded(project);
    }).catch(() => { if (active) setLoaded(null); });
    return () => { active = false; };
  }, [projectId, user?.id]);

  const project = projectId && loaded?.id === projectId ? loaded : task?.project;
  const caps = getProjectCapabilities(project, user);
  const canCancel = caps.can_manage_tasks || (caps.can_scan && !!user && task?.created_by === user.id);
  return { canCancel, canScan: caps.can_scan, canTriage: caps.can_triage };
}
