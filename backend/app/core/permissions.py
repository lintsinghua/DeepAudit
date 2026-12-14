"""System roles and project access shared by HTTP handlers and background workers."""

from enum import Enum
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import exists, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.project import Project, ProjectMember
from app.models.user import User

SYSTEM_ROLES = ("admin", "member")
SystemRole = Literal["admin", "member"]

PROJECT_MEMBER_ROLES = ("admin", "member", "viewer")
ProjectMemberRole = Literal["admin", "member", "viewer"]


def is_system_admin(user: User | Any) -> bool:
    return getattr(user, "role", None) == "admin"


def resolve_system_role(
    role: str | None, is_superuser: bool | None, *, fallback_role: str = "member"
) -> tuple[str, bool]:
    if role is not None:
        if role not in SYSTEM_ROLES:
            raise HTTPException(status_code=400, detail="无效的用户角色")
        if is_superuser is not None and (role == "admin") != bool(is_superuser):
            raise HTTPException(status_code=400, detail="role 与 is_superuser 冲突，请保持一致")
    elif is_superuser is not None:
        role = "admin" if is_superuser else "member"
    else:
        role = "admin" if fallback_role == "admin" else "member"
    return role, role == "admin"


class ProjectPermission(str, Enum):
    VIEW = "view"
    SCAN = "scan"
    TRIAGE = "triage"
    MANAGE_SOURCE = "manage_source"
    MANAGE_TASKS = "manage_tasks"
    EDIT_PROJECT = "edit_project"
    MANAGE_MEMBERS = "manage_members"
    DELETE_PROJECT = "delete_project"


_MEMBER_PERMISSIONS = frozenset(
    {ProjectPermission.VIEW, ProjectPermission.SCAN, ProjectPermission.TRIAGE}
)
_ALL_PERMISSIONS = frozenset(ProjectPermission)
_ROLE_PERMISSIONS = {
    "viewer": frozenset({ProjectPermission.VIEW}),
    "member": _MEMBER_PERMISSIONS,
    "admin": _MEMBER_PERMISSIONS
    | {
        ProjectPermission.MANAGE_SOURCE,
        ProjectPermission.MANAGE_TASKS,
        ProjectPermission.EDIT_PROJECT,
        ProjectPermission.MANAGE_MEMBERS,
    },
    "owner": _ALL_PERMISSIONS,
    "system_admin": _ALL_PERMISSIONS,
}
_CAPABILITIES = {
    "can_view": ProjectPermission.VIEW,
    "can_scan": ProjectPermission.SCAN,
    "can_triage": ProjectPermission.TRIAGE,
    "can_manage_source": ProjectPermission.MANAGE_SOURCE,
    "can_manage_tasks": ProjectPermission.MANAGE_TASKS,
    "can_edit": ProjectPermission.EDIT_PROJECT,
    "can_manage_members": ProjectPermission.MANAGE_MEMBERS,
    "can_delete": ProjectPermission.DELETE_PROJECT,
}


def resolve_project_role(
    project: Project, user: User, member_role: str | None = None
) -> str | None:
    """Apply the same precedence to single projects and prefetched membership rows."""
    if project.owner_id == user.id:
        return "owner"
    if is_system_admin(user):
        return "system_admin"
    return member_role if member_role in PROJECT_MEMBER_ROLES else None


async def get_project_effective_role(db: AsyncSession, project: Project, user: User) -> str | None:
    role = resolve_project_role(project, user)
    if role:
        return role
    member_role = await db.scalar(
        select(ProjectMember.role).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    )
    return resolve_project_role(project, user, member_role)


def has_project_permission(effective_role: str | None, permission: ProjectPermission) -> bool:
    return permission in _ROLE_PERMISSIONS.get(effective_role, ())


def compute_project_capabilities(effective_role: str | None) -> dict[str, bool]:
    return {
        key: has_project_permission(effective_role, permission)
        for key, permission in _CAPABILITIES.items()
    }


async def require_project_permission(
    db: AsyncSession,
    project_id: str,
    user: User,
    permission: ProjectPermission,
    *,
    for_update: bool = False,
    load_owner: bool = False,
    detail: str = "无权访问此项目",
) -> tuple[Project, str]:
    project = await db.get(
        Project,
        project_id,
        options=[selectinload(Project.owner)] if load_owner else None,
        with_for_update=for_update,
        populate_existing=load_owner or for_update,
    )
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    role = await get_project_effective_role(db, project, user)
    if role is None or not has_project_permission(role, permission):
        raise HTTPException(status_code=403, detail=detail)
    return project, role


async def user_has_project_permission_by_id(
    db: AsyncSession, project: Project, user_id: str, permission: ProjectPermission
) -> tuple[bool, bool]:
    user = await db.get(User, user_id, populate_existing=True)
    if user is None or not user.is_active:
        return False, False
    role = await get_project_effective_role(db, project, user)
    return has_project_permission(role, permission), is_system_admin(user)


async def require_task_mutation_permission(
    db: AsyncSession,
    project_id: str,
    created_by: str,
    user: User,
    *,
    detail: str = "无权操作此任务",
) -> tuple[Project, str]:
    project, role = await require_project_permission(
        db, project_id, user, ProjectPermission.VIEW, detail=detail
    )
    if has_project_permission(role, ProjectPermission.MANAGE_TASKS) or (
        created_by == user.id and has_project_permission(role, ProjectPermission.SCAN)
    ):
        return project, role
    raise HTTPException(status_code=403, detail=detail)


def accessible_projects_filter(user: User, *, scope: str = "all"):
    if is_system_admin(user) and scope == "all":
        return true()
    return or_(
        Project.owner_id == user.id,
        exists(
            select(1).where(
                ProjectMember.project_id == Project.id,
                ProjectMember.user_id == user.id,
                ProjectMember.role.in_(PROJECT_MEMBER_ROLES),
            )
        ),
    )
