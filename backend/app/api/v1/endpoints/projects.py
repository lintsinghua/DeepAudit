import asyncio
import json
import os
import shutil
import uuid
import zipfile
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.api import deps
from app.core.config import settings
from app.core.encryption import (
    SENSITIVE_LLM_FIELDS,
    SENSITIVE_OTHER_FIELDS,
    decrypt_config,
    decrypt_sensitive_data,
)
from app.db.session import AsyncSessionLocal, get_db
from app.models.agent_task import AgentFinding, AgentTask, AgentTaskStatus
from app.models.audit import AuditIssue, AuditTask
from app.models.project import Project
from app.models.user import User
from app.models.user_config import UserConfig
from app.services.archive import MAX_ARCHIVE_BYTES
from app.services.git_ssh_service import GitSSHOperations
from app.services.scanner import (
    get_bitbucket_branches,
    get_bitbucket_files,
    get_gitblit_branches,
    get_gitblit_files,
    get_gitea_branches,
    get_gitea_files,
    get_github_branches,
    get_github_files,
    get_gitlab_branches,
    get_gitlab_files,
    is_text_file,
    scan_repo_task,
    should_exclude,
)
from app.services.zip_storage import (
    delete_project_zip,
    get_project_zip_meta,
    is_valid_project_id,
    open_project_zip,
    save_project_zip,
)
from app.utils.async_utils import prepare_in_thread
from app.utils.git_transport import validate_git_url
from app.utils.repo_utils import repository_token

router = APIRouter()


async def _require_git_url(url: str | None, repo_type: str | None) -> None:
    if not await asyncio.to_thread(validate_git_url, url, repo_type):
        raise HTTPException(status_code=400, detail="无效或未获授权的仓库 URL")


# Schemas
class ProjectCreate(BaseModel):
    name: str
    source_type: str | None = "repository"  # 'repository' 或 'zip'
    repository_url: str | None = None
    repository_type: str | None = "other"  # github, gitlab, other
    description: str | None = None
    default_branch: str | None = "main"
    programming_languages: list[str] | None = None


class ProjectUpdate(BaseModel):
    name: str | None = None
    source_type: str | None = None
    repository_url: str | None = None
    repository_type: str | None = None
    description: str | None = None
    default_branch: str | None = None
    programming_languages: list[str] | None = None


class OwnerSchema(BaseModel):
    id: str
    email: str | None = None
    full_name: str | None = None
    avatar_url: str | None = None
    role: str | None = None

    class Config:
        from_attributes = True


class ProjectResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    source_type: str | None = "repository"  # 'repository' 或 'zip'
    repository_url: str | None = None
    repository_type: str | None = None  # github, gitlab, other
    default_branch: str | None = None
    programming_languages: str | None = None
    owner_id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime | None = None
    owner: OwnerSchema | None = None

    class Config:
        from_attributes = True


class StatsResponse(BaseModel):
    total_projects: int
    active_projects: int
    total_tasks: int
    completed_tasks: int
    total_issues: int
    resolved_issues: int
    avg_quality_score: float = 0.0


@router.post("/", response_model=ProjectResponse)
async def create_project(
    *,
    db: AsyncSession = Depends(get_db),
    project_in: ProjectCreate,
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Create new project.
    """
    import json

    # 根据 source_type 设置默认值
    source_type = project_in.source_type or "repository"
    if source_type == "repository" and project_in.repository_url is not None:
        await _require_git_url(project_in.repository_url, project_in.repository_type)

    project = Project(
        name=project_in.name,
        source_type=source_type,
        repository_url=project_in.repository_url if source_type == "repository" else None,
        repository_type=project_in.repository_type or "other"
        if source_type == "repository"
        else "other",
        description=project_in.description,
        default_branch=project_in.default_branch or "main",
        programming_languages=json.dumps(project_in.programming_languages or []),
        owner_id=current_user.id,
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return project


@router.get("/", response_model=list[ProjectResponse])
async def read_projects(
    db: AsyncSession = Depends(get_db),
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    include_deleted: bool = False,
    current_user: User = Depends(deps.get_current_user),
    search: Annotated[str | None, Query()] = None,
    source_type: Annotated[str | None, Query()] = None,
    response: Response = None,
) -> Any:
    """
    Retrieve projects for current user.
    """
    filters = [Project.owner_id == current_user.id]
    if not include_deleted:
        filters.append(Project.is_active.is_(True))
    if source_type in ("repository", "zip"):
        filters.append(Project.source_type == source_type)
    term = (search or "").strip()
    if term:
        escaped = term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        pattern = f"%{escaped}%"
        filters.append(
            or_(
                Project.name.ilike(pattern, escape="\\"),
                Project.description.ilike(pattern, escape="\\"),
                Project.repository_url.ilike(pattern, escape="\\"),
            )
        )

    if response is not None:
        total = await db.scalar(select(func.count(Project.id)).where(*filters))
        response.headers["X-Total-Count"] = str(total)

    query = (
        select(Project)
        .options(selectinload(Project.owner))
        .where(*filters)
        .order_by(Project.created_at.desc(), Project.id.desc())
        .offset(skip)
        .limit(limit)
    )
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/deleted", response_model=list[ProjectResponse])
async def read_deleted_projects(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Retrieve deleted (soft-deleted) projects for current user.
    """
    result = await db.execute(
        select(Project)
        .options(selectinload(Project.owner))
        .where(Project.owner_id == current_user.id)
        .where(Project.is_active.is_(False))
        .order_by(Project.updated_at.desc())
    )
    return result.scalars().all()


@router.get("/stats", response_model=StatsResponse)
async def get_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Get statistics for current user.
    """
    # 只统计当前用户的项目
    projects_result = await db.execute(select(Project).where(Project.owner_id == current_user.id))
    projects = projects_result.scalars().all()
    project_ids = [p.id for p in projects]

    # 统计旧的 AuditTask
    tasks_result = await db.execute(
        select(AuditTask).where(AuditTask.project_id.in_(project_ids))
        if project_ids
        else select(AuditTask).where(False)
    )
    tasks = tasks_result.scalars().all()
    task_ids = [t.id for t in tasks]

    # 统计旧的 AuditIssue
    issues_result = await db.execute(
        select(AuditIssue).where(AuditIssue.task_id.in_(task_ids))
        if task_ids
        else select(AuditIssue).where(False)
    )
    issues = issues_result.scalars().all()

    # 🔥 同时统计新的 AgentTask
    agent_tasks_result = await db.execute(
        select(AgentTask).where(AgentTask.project_id.in_(project_ids))
        if project_ids
        else select(AgentTask).where(False)
    )
    agent_tasks = agent_tasks_result.scalars().all()
    agent_task_ids = [t.id for t in agent_tasks]

    # 🔥 统计 AgentFinding
    agent_findings_result = await db.execute(
        select(AgentFinding).where(AgentFinding.task_id.in_(agent_task_ids))
        if agent_task_ids
        else select(AgentFinding).where(False)
    )
    agent_findings = agent_findings_result.scalars().all()

    # 合并统计（旧任务 + 新 Agent 任务）
    total_tasks = len(tasks) + len(agent_tasks)
    completed_tasks = len([t for t in tasks if t.status == "completed"]) + len(
        [t for t in agent_tasks if t.status == AgentTaskStatus.COMPLETED]
    )
    total_issues = len(issues) + len(agent_findings)
    resolved_issues = len([i for i in issues if i.status == "resolved"]) + len(
        [f for f in agent_findings if f.status in ("fixed", "wont_fix", "false_positive")]
    )

    # 计算平均质量分（只统计已完成且有质量分的任务）
    quality_scores = [
        t.quality_score
        for t in tasks
        if t.status == "completed" and t.quality_score and t.quality_score > 0
    ] + [
        t.quality_score
        for t in agent_tasks
        if t.status == AgentTaskStatus.COMPLETED and t.quality_score and t.quality_score > 0
    ]
    avg_quality_score = sum(quality_scores) / len(quality_scores) if quality_scores else 0.0

    return {
        "total_projects": len(projects),
        "active_projects": len([p for p in projects if p.is_active]),
        "total_tasks": total_tasks,
        "completed_tasks": completed_tasks,
        "total_issues": total_issues,
        "resolved_issues": resolved_issues,
        "avg_quality_score": avg_quality_score,
    }


@router.get("/{id}", response_model=ProjectResponse)
async def read_project(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Get project by ID.
    """
    result = await db.execute(
        select(Project).options(selectinload(Project.owner)).where(Project.id == id)
    )
    project = result.scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 检查权限：只有项目所有者可以查看
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权查看此项目")

    return project


@router.put("/{id}", response_model=ProjectResponse)
async def update_project(
    id: str,
    *,
    db: AsyncSession = Depends(get_db),
    project_in: ProjectUpdate,
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Update project.
    """
    import json

    result = await db.execute(select(Project).where(Project.id == id))
    project = result.scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 检查权限：只有项目所有者可以更新
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权更新此项目")

    update_data = project_in.model_dump(exclude_unset=True)
    if {"source_type", "repository_type", "repository_url"} & update_data.keys():
        url = update_data.get("repository_url", project.repository_url)
        source_type = update_data.get("source_type", project.source_type)
        if source_type == "zip":
            update_data["repository_url"] = None
        elif url is not None:
            await _require_git_url(url, update_data.get("repository_type", project.repository_type))
    if "programming_languages" in update_data and update_data["programming_languages"] is not None:
        update_data["programming_languages"] = json.dumps(update_data["programming_languages"])

    for field, value in update_data.items():
        setattr(project, field, value)

    project.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(project)
    return project


@router.delete("/{id}")
async def delete_project(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Soft delete project.
    """
    result = await db.execute(select(Project).where(Project.id == id))
    project = result.scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 检查权限：只有项目所有者可以删除
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权删除此项目")

    project.is_active = False
    project.updated_at = datetime.now(UTC)
    await db.commit()
    return {"message": "项目已删除"}


@router.post("/{id}/restore")
async def restore_project(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Restore soft-deleted project.
    """
    result = await db.execute(select(Project).where(Project.id == id))
    project = result.scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 检查权限：只有项目所有者可以恢复
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权恢复此项目")

    project.is_active = True
    project.updated_at = datetime.now(UTC)
    await db.commit()
    return {"message": "项目已恢复"}


@router.delete("/{id}/permanent")
async def permanently_delete_project(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Permanently delete project.
    """
    result = await db.execute(select(Project).where(Project.id == id))
    project = result.scalars().first()
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 检查权限：只有项目所有者可以永久删除
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权永久删除此项目")

    # 如果是ZIP类型项目，删除关联的ZIP文件和元数据
    if project.source_type == "zip":
        try:
            await delete_project_zip(id)
            print(f"[Project] 已删除项目 {id} 的ZIP文件")
        except Exception as e:
            print(f"[Warning] 删除ZIP文件失败: {e}")

    await db.delete(project)
    await db.commit()
    return {"message": "项目已永久删除"}


@router.get("/{id}/files")
async def get_project_files(
    id: str,
    branch: str | None = None,
    exclude_patterns: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Get list of files in the project.
    可选参数:
    - branch: 指定仓库分支（仅对仓库类型项目有效）
    - exclude_patterns: JSON 格式的排除模式数组，如 ["node_modules/**", "*.log"]
    """
    project = await db.get(Project, id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # Check permissions
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权查看此项目")

    # 解析排除模式
    parsed_exclude_patterns = []
    if exclude_patterns:
        try:
            parsed_exclude_patterns = json.loads(exclude_patterns)
        except json.JSONDecodeError:
            pass

    files = []

    if project.source_type == "zip":
        # Handle ZIP project
        try:
            async with open_project_zip(id, project.owner_id) as archive:
                with zipfile.ZipFile(archive) as zip_ref:
                    for file_info in zip_ref.infolist():
                        name = file_info.filename
                        if (
                            not file_info.is_dir()
                            and not should_exclude(name, parsed_exclude_patterns)
                            and is_text_file(name)
                        ):
                            files.append({"path": name, "size": file_info.file_size})
        except FileNotFoundError:
            return []
        except Exception as e:
            print(f"Error reading zip file: {e}")
            raise HTTPException(status_code=500, detail="无法读取项目文件") from None

    elif project.source_type == "repository":
        # Handle Repository project
        if not project.repository_url:
            return []
        await _require_git_url(project.repository_url, project.repository_type)

        # Get tokens from user config
        from sqlalchemy.future import select

        result = await db.execute(select(UserConfig).where(UserConfig.user_id == current_user.id))
        config = result.scalar_one_or_none()

        other_config = {}
        ssh_private_key = None

        if config and config.other_config:
            other_config = decrypt_config(json.loads(config.other_config), SENSITIVE_OTHER_FIELDS)
            if other_config.get("sshPrivateKey"):
                ssh_private_key = decrypt_sensitive_data(other_config["sshPrivateKey"])

        # 检查是否为SSH URL
        is_ssh_url = GitSSHOperations.is_ssh_url(project.repository_url)
        repo_type = project.repository_type or "other"
        target_branch = branch or project.default_branch or "main"

        try:
            if is_ssh_url:
                # 使用SSH方式获取文件列表
                if not ssh_private_key:
                    raise HTTPException(
                        status_code=400,
                        detail="仓库使用SSH URL，但未配置SSH密钥。请先在设置中生成SSH密钥。",
                    )

                print(f"🔐 使用SSH方式获取文件列表: {project.repository_url}")
                files_with_content = await prepare_in_thread(
                    GitSSHOperations.get_repo_files_via_ssh,
                    project.repository_url,
                    ssh_private_key,
                    target_branch,
                    parsed_exclude_patterns,
                    max_file_size=settings.MAX_FILE_SIZE_BYTES if repo_type == "gitblit" else None,
                )
                files = [
                    {
                        "path": f["path"],
                        "size": f["size"] if repo_type == "gitblit" else len(f["content"]),
                    }
                    for f in files_with_content
                ]
            else:
                # 使用API方式获取文件列表
                token = repository_token(
                    repo_type, other_config, is_superuser=current_user.is_superuser
                )

                if repo_type == "github":
                    # 传入用户自定义排除模式
                    repo_files = await get_github_files(
                        project.repository_url, target_branch, token, parsed_exclude_patterns
                    )
                elif repo_type == "gitlab":
                    # 传入用户自定义排除模式
                    repo_files = await get_gitlab_files(
                        project.repository_url, target_branch, token, parsed_exclude_patterns
                    )
                elif repo_type == "gitea":
                    repo_files = await get_gitea_files(
                        project.repository_url, target_branch, token, parsed_exclude_patterns
                    )
                elif repo_type == "bitbucket":
                    repo_files = await get_bitbucket_files(
                        project.repository_url, target_branch, token, parsed_exclude_patterns
                    )
                elif repo_type == "gitblit":
                    repo_files = await get_gitblit_files(
                        project.repository_url, target_branch, token, parsed_exclude_patterns
                    )
                else:
                    raise HTTPException(status_code=400, detail="不支持的仓库类型")
                files = [
                    {"path": f["path"], "size": f["size"] if repo_type == "gitblit" else 0}
                    for f in repo_files
                ]
        except HTTPException:
            raise
        except Exception as e:
            print(f"Error fetching repo files: {e}")
            raise HTTPException(status_code=500, detail=f"无法获取仓库文件: {str(e)}") from e

    return files


class ScanRequest(BaseModel):
    file_paths: list[str] | None = None
    full_scan: bool = True
    exclude_patterns: list[str] | None = None
    branch_name: str | None = None
    rule_set_id: str | None = None
    prompt_template_id: str | None = None


@router.post("/{id}/scan")
async def scan_project(
    id: str,
    background_tasks: BackgroundTasks,
    scan_request: ScanRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Start a scan task.
    """
    project = await db.get(Project, id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权扫描此项目")
    if project.source_type == "repository":
        await _require_git_url(project.repository_url, project.repository_type)

    # 获取分支和排除模式
    branch_name = scan_request.branch_name if scan_request else None
    exclude_patterns = scan_request.exclude_patterns if scan_request else None

    # Create Task Record
    task = AuditTask(
        project_id=project.id,
        created_by=current_user.id,
        task_type="repository",
        status="pending",
        branch_name=branch_name or project.default_branch or "main",
        exclude_patterns=json.dumps(exclude_patterns or []),
        scan_config=json.dumps(scan_request.dict()) if scan_request else "{}",
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)

    # 获取用户配置（包含解密敏感字段）
    result = await db.execute(select(UserConfig).where(UserConfig.user_id == current_user.id))
    config = result.scalar_one_or_none()
    user_config = {}
    if config:
        llm_config = json.loads(config.llm_config) if config.llm_config else {}
        other_config = json.loads(config.other_config) if config.other_config else {}
        # 解密敏感字段
        llm_config = decrypt_config(llm_config, SENSITIVE_LLM_FIELDS)
        other_config = decrypt_config(other_config, SENSITIVE_OTHER_FIELDS)
        user_config = {
            "llmConfig": llm_config,
            "otherConfig": other_config,
        }

    # 将扫描配置注入到 user_config 中，以便 scan_repo_task 使用
    if scan_request:
        user_config["scan_config"] = {
            "file_paths": scan_request.file_paths or [],
            "exclude_patterns": scan_request.exclude_patterns or [],
            "rule_set_id": scan_request.rule_set_id,
            "prompt_template_id": scan_request.prompt_template_id,
        }
    # Trigger Background Task
    background_tasks.add_task(scan_repo_task, task.id, AsyncSessionLocal, user_config)

    return {"task_id": task.id, "status": "started"}


# ============ ZIP文件管理端点 ============


class ZipFileMetaResponse(BaseModel):
    has_file: bool
    original_filename: str | None = None
    file_size: int | None = None
    uploaded_at: str | None = None


@router.get("/{id}/zip", response_model=ZipFileMetaResponse)
async def get_project_zip_info(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    获取项目ZIP文件信息
    """
    project = await db.get(Project, id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    if project.owner_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权查看此项目")

    # 获取元数据
    meta = await get_project_zip_meta(id, owner_id=project.owner_id)
    if meta:
        return {
            "has_file": True,
            "original_filename": meta.get("original_filename"),
            "file_size": meta.get("file_size"),
            "uploaded_at": meta.get("uploaded_at"),
        }

    return {"has_file": False}


@router.post("/{id}/zip")
async def upload_project_zip(
    id: str,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    上传或更新项目ZIP文件
    """
    if not is_valid_project_id(id):
        raise HTTPException(status_code=400, detail="无效的项目 ID")
    project = await db.get(Project, id, with_for_update=True)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 检查权限
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权操作此项目")

    # 检查项目类型
    if project.source_type != "zip":
        raise HTTPException(status_code=400, detail="仅ZIP类型项目可以上传ZIP文件")

    # 验证文件类型
    if not file.filename.lower().endswith(".zip"):
        raise HTTPException(status_code=400, detail="请上传ZIP格式文件")

    # 保存到临时文件
    temp_file_id = str(uuid.uuid4())
    temp_file_path = f"/tmp/{temp_file_id}.zip"

    try:
        with open(temp_file_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        # 检查文件大小
        file_size = os.path.getsize(temp_file_path)
        if file_size > MAX_ARCHIVE_BYTES:
            raise HTTPException(status_code=400, detail="文件大小不能超过500MB")

        # 保存到持久化存储
        meta = await save_project_zip(id, temp_file_path, file.filename, owner_id=project.owner_id)

        return {
            "message": "ZIP文件上传成功",
            "original_filename": meta["original_filename"],
            "file_size": meta["file_size"],
            "uploaded_at": meta["uploaded_at"],
        }
    finally:
        # 清理临时文件
        if os.path.exists(temp_file_path):
            os.remove(temp_file_path)


@router.delete("/{id}/zip")
async def delete_project_zip_file(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    删除项目ZIP文件
    """
    project = await db.get(Project, id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")

    # 检查权限
    if project.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="无权操作此项目")

    deleted = await delete_project_zip(id)

    if deleted:
        return {"message": "ZIP文件已删除"}
    else:
        return {"message": "没有找到ZIP文件"}


# ============ 分支管理端点 ============


@router.get("/{id}/branches")
async def get_project_branches(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    获取项目仓库的分支列表
    """
    project = await db.get(Project, id)
    if not project:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.owner_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权查看此项目")

    # 检查是否为仓库类型项目
    if project.source_type != "repository":
        raise HTTPException(status_code=400, detail="仅仓库类型项目支持获取分支")

    if not project.repository_url:
        raise HTTPException(status_code=400, detail="项目未配置仓库地址")
    await _require_git_url(project.repository_url, project.repository_type)

    # 获取用户配置的 Token
    config = await db.execute(select(UserConfig).where(UserConfig.user_id == current_user.id))
    config = config.scalar_one_or_none()

    other_config = {}
    if config and config.other_config:
        other_config = decrypt_config(json.loads(config.other_config), SENSITIVE_OTHER_FIELDS)

    repo_type = project.repository_type or "other"
    token = repository_token(repo_type, other_config, is_superuser=current_user.is_superuser)

    # 详细日志
    print(f"[Branch] 项目: {project.name}, 类型: {repo_type}")

    try:
        if repo_type == "github":
            if not token:
                print("[Branch] 警告: GitHub Token 未配置，可能会遇到 API 限制")
            branches = await get_github_branches(project.repository_url, token)
        elif repo_type == "gitlab":
            if not token:
                print("[Branch] 警告: GitLab Token 未配置，可能无法访问私有仓库")
            branches = await get_gitlab_branches(project.repository_url, token)
        elif repo_type == "gitea":
            if not token:
                print("[Branch] 警告: Gitea Token 未配置，可能无法访问私有仓库")
            branches = await get_gitea_branches(project.repository_url, token)
        elif repo_type == "bitbucket":
            branches = await get_bitbucket_branches(project.repository_url, token)
        elif repo_type == "gitblit":
            if GitSSHOperations.is_ssh_url(project.repository_url):
                key = decrypt_sensitive_data(other_config.get("sshPrivateKey", ""))
                branches = await get_gitblit_branches(project.repository_url, ssh_private_key=key)
            else:
                branches = await get_gitblit_branches(project.repository_url, token)
        else:
            # 对于其他类型，返回默认分支
            print(f"[Branch] 仓库类型 '{repo_type}' 不支持获取分支，返回默认分支")
            branches = [project.default_branch or "main"]

        print(f"[Branch] 成功获取 {len(branches)} 个分支")

        # 将默认分支放在第一位
        default_branch = project.default_branch or "main"
        if default_branch in branches:
            branches.remove(default_branch)
            branches.insert(0, default_branch)

        return {"branches": branches, "default_branch": default_branch}

    except Exception as e:
        error_msg = str(e)
        print(f"[Branch] 获取分支列表失败: {error_msg}")
        # 返回默认分支作为后备
        return {
            "branches": [project.default_branch or "main"],
            "default_branch": project.default_branch or "main",
            "error": str(e),
        }
