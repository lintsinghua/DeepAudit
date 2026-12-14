from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, EmailStr
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api import deps
from app.core.permissions import ProjectMemberRole, ProjectPermission, require_project_permission
from app.db.session import get_db
from app.models.project import ProjectMember
from app.models.user import User

router = APIRouter()


class MemberCandidateSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str | None = None
    full_name: str | None = None
    avatar_url: str | None = None


class UserSchema(MemberCandidateSchema):
    role: str | None = None


class ProjectMemberSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    user_id: str
    role: str
    permissions: str | None = None
    joined_at: datetime
    created_at: datetime
    user: UserSchema | None = None


class AddMemberRequest(BaseModel):
    user_id: str | None = None
    email: EmailStr | None = None
    role: ProjectMemberRole = "member"


class UpdateMemberRequest(BaseModel):
    role: ProjectMemberRole | None = None
    permissions: str | None = None


@router.get("/{project_id}/members", response_model=list[ProjectMemberSchema])
async def get_project_members(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """Get all members of a project."""
    await require_project_permission(
        db, project_id, current_user, ProjectPermission.VIEW, detail="无权查看项目成员"
    )
    result = await db.execute(
        select(ProjectMember)
        .options(selectinload(ProjectMember.user))
        .where(ProjectMember.project_id == project_id)
        .order_by(ProjectMember.joined_at.desc())
    )
    return result.scalars().all()


@router.get("/{project_id}/member-candidates", response_model=list[MemberCandidateSchema])
async def get_member_candidates(
    project_id: str,
    q: str = Query(..., min_length=2, max_length=100),
    limit: int = Query(10, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    project, _ = await require_project_permission(
        db, project_id, current_user, ProjectPermission.MANAGE_MEMBERS
    )
    term = q.strip()
    if len(term) < 2:
        raise HTTPException(status_code=400, detail="请至少输入两个字符")
    escaped = term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
    pattern = f"%{escaped}%"
    existing = select(ProjectMember.user_id).where(ProjectMember.project_id == project_id)
    result = await db.execute(
        select(User.id, User.email, User.full_name, User.avatar_url)
        .where(
            User.is_active.is_(True),
            User.id != project.owner_id,
            User.id.not_in(existing),
            or_(User.email.ilike(pattern, escape="\\"), User.full_name.ilike(pattern, escape="\\")),
        )
        .order_by(User.email)
        .limit(limit)
    )
    return result.all()


@router.post("/{project_id}/members", response_model=ProjectMemberSchema)
async def add_project_member(
    project_id: str,
    member_in: AddMemberRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """Add a member to a project."""
    # Serialize membership changes on the project. Legacy membership rows have no unique pair.
    project, actor_role = await require_project_permission(
        db, project_id, current_user, ProjectPermission.MANAGE_MEMBERS, for_update=True
    )
    if actor_role == "admin" and member_in.role == "admin":
        raise HTTPException(status_code=403, detail="项目管理员仅可添加成员或访客角色")
    if member_in.user_id:
        user = await db.get(User, member_in.user_id)
    elif member_in.email:
        user = await db.scalar(
            select(User).where(func.lower(User.email) == member_in.email.lower())
        )
    else:
        raise HTTPException(status_code=400, detail="请提供用户 ID 或邮箱")
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if not user.is_active:
        raise HTTPException(status_code=400, detail="无法添加已禁用的用户")
    if user.id == project.owner_id:
        raise HTTPException(status_code=400, detail="项目所有者无需重复添加为成员")

    existing = await db.scalar(
        select(ProjectMember.id).where(
            ProjectMember.project_id == project_id, ProjectMember.user_id == user.id
        )
    )
    if existing is not None:
        raise HTTPException(status_code=400, detail="用户已是项目成员")

    member = ProjectMember(
        project_id=project_id, user_id=user.id, role=member_in.role, permissions="{}"
    )
    db.add(member)
    await db.commit()
    await db.refresh(member, attribute_names=["id", "joined_at", "created_at", "user"])
    return member


async def _get_member(db: AsyncSession, project_id: str, member_id: str) -> ProjectMember:
    member = await db.scalar(
        select(ProjectMember).where(
            ProjectMember.id == member_id, ProjectMember.project_id == project_id
        )
    )
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    return member


@router.put("/{project_id}/members/{member_id}", response_model=ProjectMemberSchema)
async def update_project_member(
    project_id: str,
    member_id: str,
    member_update: UpdateMemberRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """Update a project member's role or permissions."""
    _, actor_role = await require_project_permission(
        db, project_id, current_user, ProjectPermission.MANAGE_MEMBERS, for_update=True
    )
    member = await _get_member(db, project_id, member_id)
    if actor_role == "admin":
        if member.role == "admin":
            raise HTTPException(status_code=403, detail="项目管理员无权修改其他管理员角色")
        if member_update.role == "admin":
            raise HTTPException(status_code=403, detail="项目管理员无权授予管理员角色")

    if member_update.role:
        member.role = member_update.role
    if member_update.permissions:
        member.permissions = member_update.permissions
    await db.commit()
    await db.refresh(member, attribute_names=["user"])
    return member


@router.delete("/{project_id}/members/{member_id}")
async def remove_project_member(
    project_id: str,
    member_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """Remove a member from a project."""
    _, actor_role = await require_project_permission(
        db, project_id, current_user, ProjectPermission.MANAGE_MEMBERS, for_update=True
    )
    member = await _get_member(db, project_id, member_id)
    if actor_role == "admin" and member.role == "admin" and member.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="项目管理员无权移除其他管理员")
    await db.delete(member)
    await db.commit()
    return {"message": "成员已移除"}
