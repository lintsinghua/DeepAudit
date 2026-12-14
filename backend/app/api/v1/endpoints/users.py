import asyncio
import json
from contextlib import ExitStack
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import deps
from app.core import security
from app.core.permissions import SYSTEM_ROLES, is_system_admin, resolve_system_role
from app.db.session import get_db
from app.models import (
    AgentTask,
    AuditIssue,
    AuditRule,
    AuditRuleSet,
    AuditTask,
    InstantAnalysis,
    Project,
    ProjectMember,
    PromptTemplate,
    User,
    UserConfig,
)
from app.schemas.user import User as UserSchema
from app.schemas.user import UserCreate, UserListResponse, UserUpdate
from app.services import zip_storage

router = APIRouter()


async def _check_email(db: AsyncSession, email: str, user_id: str | None = None) -> None:
    query = select(User.id).where(func.lower(User.email) == email.lower())
    if user_id is not None:
        query = query.where(User.id != user_id)
    if await db.scalar(query.limit(1)) is not None:
        raise HTTPException(status_code=400, detail="该邮箱已被注册")


async def _load_user_for_change(
    db: AsyncSession, user_id: str, *, protect_admins: bool = True
) -> User:
    if protect_admins:
        # Lock in a consistent order before checking the count, even for concurrent demotions.
        await db.execute(
            select(User.id)
            .where(User.role == "admin", User.is_active.is_(True))
            .order_by(User.id)
            .with_for_update()
        )
    user = await db.get(User, user_id, with_for_update=True, populate_existing=True)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


async def _protect_last_admin(db: AsyncSession, user: User) -> None:
    if is_system_admin(user) and user.is_active:
        others = await db.scalar(
            select(func.count(User.id)).where(
                User.id != user.id, User.role == "admin", User.is_active.is_(True)
            )
        )
        if not others:
            raise HTTPException(status_code=400, detail="不能禁用或降级系统中最后一个活跃管理员")


async def _apply_user_update(db: AsyncSession, user: User, update_data: dict) -> None:
    if "email" in update_data:
        email = update_data["email"]
        if email is None:
            raise HTTPException(status_code=400, detail="邮箱不能为空")
        if email != user.email:
            await _check_email(db, email, user.id)

    disabled = user.is_active and update_data.get("is_active") is False
    demoted = is_system_admin(user) and update_data.get("role") == "member"
    if disabled or demoted:
        await _protect_last_admin(db, user)

    password = update_data.pop("password", None)
    if password:
        user.hashed_password = await asyncio.to_thread(security.get_password_hash, password)
    if password or disabled or demoted:
        # Increment once in the same UPDATE, even for overlapping password resets.
        user.token_version = User.token_version + 1
    for field, value in update_data.items():
        setattr(user, field, value)


@router.get("/", response_model=UserListResponse)
async def read_users(
    db: AsyncSession = Depends(get_db),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    search: str | None = Query(None, description="搜索关键词"),
    role: str | None = Query(None, description="角色筛选"),
    is_active: bool | None = Query(None, description="状态筛选"),
    current_user: User = Depends(deps.get_current_admin),
) -> Any:
    """获取用户列表（支持分页、搜索、筛选）"""
    filters = []
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        pattern = f"%{escaped}%"
        filters.append(
            or_(
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
                User.phone.ilike(pattern, escape="\\"),
            )
        )
    if role is not None:
        if role not in SYSTEM_ROLES:
            raise HTTPException(status_code=400, detail="无效的用户角色")
        filters.append(User.role == role)
    if is_active is not None:
        filters.append(User.is_active.is_(is_active))

    total = await db.scalar(select(func.count(User.id)).where(*filters))
    query = (
        select(User)
        .where(*filters)
        .order_by(User.created_at.desc(), User.id)
        .offset(skip)
        .limit(limit)
    )
    users = (await db.scalars(query)).all()
    return {"users": users, "total": total, "skip": skip, "limit": limit}


@router.post("/", response_model=UserSchema)
async def create_user(
    *,
    db: AsyncSession = Depends(get_db),
    user_in: UserCreate,
    current_user: User = Depends(deps.get_current_admin),
) -> Any:
    """创建新用户（仅管理员）"""
    email = user_in.email.strip()
    await _check_email(db, email)
    supplied = user_in.model_fields_set
    role, is_superuser = resolve_system_role(
        user_in.role if "role" in supplied else None,
        user_in.is_superuser if "is_superuser" in supplied else None,
    )
    db_user = User(
        email=email,
        hashed_password=await asyncio.to_thread(security.get_password_hash, user_in.password),
        full_name=user_in.full_name,
        phone=user_in.phone,
        role=role,
        is_active=user_in.is_active if user_in.is_active is not None else True,
        is_superuser=is_superuser,
    )
    db.add(db_user)
    await db.commit()
    await db.refresh(db_user)
    return db_user


@router.get("/me", response_model=UserSchema)
async def read_user_me(current_user: User = Depends(deps.get_current_user)) -> Any:
    """获取当前用户信息"""
    return current_user


@router.put("/me", response_model=UserSchema)
async def update_user_me(
    *,
    db: AsyncSession = Depends(get_db),
    user_in: UserUpdate,
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """更新当前用户信息"""
    update_data = user_in.model_dump(
        exclude_unset=True, exclude={"role", "is_superuser", "is_active"}
    )
    await _apply_user_update(db, current_user, update_data)
    await db.commit()
    await db.refresh(current_user)
    return current_user


@router.get("/{user_id}", response_model=UserSchema)
async def read_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """获取指定用户信息"""
    if user_id != current_user.id and not is_system_admin(current_user):
        raise HTTPException(status_code=403, detail="无权查看其他用户资料")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalars().first()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


@router.put("/{user_id}", response_model=UserSchema)
async def update_user(
    user_id: str,
    *,
    db: AsyncSession = Depends(get_db),
    user_in: UserUpdate,
    current_user: User = Depends(deps.get_current_admin),
) -> Any:
    """更新用户信息（仅管理员）"""
    update_data = user_in.model_dump(exclude_unset=True)
    user = await _load_user_for_change(
        db,
        user_id,
        protect_admins=not {"role", "is_superuser", "is_active"}.isdisjoint(update_data),
    )
    if update_data.get("is_active") is None:
        update_data.pop("is_active", None)
    if "role" in update_data or "is_superuser" in update_data:
        update_data["role"], update_data["is_superuser"] = resolve_system_role(
            update_data.get("role"), update_data.get("is_superuser"), fallback_role=user.role
        )
    if user.id == current_user.id:
        if update_data.get("is_active") is False:
            raise HTTPException(status_code=400, detail="不能禁用自己的账户")
        if is_system_admin(user) and update_data.get("role") == "member":
            raise HTTPException(status_code=400, detail="不能降级自己的管理员权限")

    await _apply_user_update(db, user, update_data)
    await db.commit()
    await db.refresh(user)
    return user


def _write_zip_metadata(path: Path, metadata: dict) -> None:
    with zip_storage._atomic_file(path, "w") as output:
        json.dump(metadata, output)


async def _reassign_work(
    db: AsyncSession, user_id: str, target_id: str, rollback: ExitStack
) -> None:
    if user_id == target_id:
        raise HTTPException(status_code=400, detail="不能将归属转移给待删除用户")
    target = await db.get(User, target_id, with_for_update=True, populate_existing=True)
    if target is None:
        raise HTTPException(status_code=404, detail="转移目标用户不存在")
    if not target.is_active:
        raise HTTPException(status_code=400, detail="转移目标用户已被禁用")

    project_ids = (
        await db.scalars(
            select(Project.id)
            .where(Project.owner_id == user_id)
            .order_by(Project.id)
            .with_for_update()
        )
    ).all()
    if project_ids:
        await db.execute(
            delete(ProjectMember).where(
                ProjectMember.project_id.in_(project_ids), ProjectMember.user_id == target_id
            )
        )
        await db.execute(
            update(Project).where(Project.owner_id == user_id).values(owner_id=target_id)
        )
        # An attachment may outlive a change of source type. Never claim a different owner's ZIP.
        for project_id in project_ids:
            meta = await zip_storage.get_project_zip_meta(project_id, owner_id=user_id)
            if meta is not None:
                path = zip_storage.get_project_zip_meta_path(project_id)
                _write_zip_metadata(path, {**meta, "owner_id": target_id})
                rollback.callback(_write_zip_metadata, path, meta)
    for model in (AuditTask, AgentTask):
        await db.execute(
            update(model).where(model.created_by == user_id).values(created_by=target_id)
        )


async def _remove_personal_data(db: AsyncSession, user_id: str) -> None:
    for model in (ProjectMember, UserConfig, InstantAnalysis):
        await db.execute(delete(model).where(model.user_id == user_id))

    # Bulk DELETE does not run the ORM's delete-orphan cascade.
    private_sets = select(AuditRuleSet.id).where(
        AuditRuleSet.created_by == user_id, AuditRuleSet.is_system.is_(False)
    )
    await db.execute(delete(AuditRule).where(AuditRule.rule_set_id.in_(private_sets)))
    for model in (PromptTemplate, AuditRuleSet):
        await db.execute(
            delete(model).where(model.created_by == user_id, model.is_system.is_(False))
        )
        await db.execute(
            update(model)
            .where(model.created_by == user_id, model.is_system.is_(True))
            .values(created_by=None)
        )
    await db.execute(
        update(AuditIssue).where(AuditIssue.resolved_by == user_id).values(resolved_by=None)
    )


@router.delete("/{user_id}")
async def delete_user(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_admin),
    reassign_to: Annotated[
        str | None, Query(description="可选：删除前将项目与任务归属转移给指定活跃用户 ID")
    ] = None,
) -> Any:
    """删除用户（仅管理员）"""
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="不能删除自己的账户")
    user = await _load_user_for_change(db, user_id)
    await _protect_last_admin(db, user)

    with ExitStack() as rollback:
        if reassign_to is not None:
            await _reassign_work(db, user_id, reassign_to, rollback)
        elif await db.scalar(
            select(
                or_(
                    select(Project.id).where(Project.owner_id == user_id).exists(),
                    select(AuditTask.id).where(AuditTask.created_by == user_id).exists(),
                    select(AgentTask.id).where(AgentTask.created_by == user_id).exists(),
                )
            )
        ):
            raise HTTPException(
                status_code=409,
                detail="该用户仍有关联的项目或审计任务，建议改为禁用账户，或指定转移目标用户后再删除",
            )
        await _remove_personal_data(db, user_id)
        await db.delete(user)
        await db.commit()
        rollback.pop_all()
    return {"message": "用户已删除"}


@router.post("/{user_id}/toggle-status", response_model=UserSchema)
async def toggle_user_status(
    user_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_admin),
) -> Any:
    """切换用户状态（启用/禁用）"""
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="不能禁用自己的账户")
    user = await _load_user_for_change(db, user_id)
    await _apply_user_update(db, user, {"is_active": not user.is_active})
    await db.commit()
    await db.refresh(user)
    return user
