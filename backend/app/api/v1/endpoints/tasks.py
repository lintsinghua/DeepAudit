from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import contains_eager, selectinload

from app.api import deps
from app.core.permissions import (
    ProjectPermission,
    accessible_projects_filter,
    require_project_permission,
    require_task_mutation_permission,
)
from app.db.session import get_db
from app.models.audit import AuditIssue, AuditTask
from app.models.project import Project
from app.models.user import User
from app.services.report_generator import ReportGenerator
from app.services.scanner import task_control

router = APIRouter()


# Schemas
class AuditIssueSchema(BaseModel):
    id: str
    task_id: str
    file_path: str
    line_number: int | None = None
    column_number: int | None = None
    issue_type: str
    severity: str
    title: str | None = None
    message: str | None = None
    description: str | None = None
    suggestion: str | None = None
    code_snippet: str | None = None
    ai_explanation: str | None = None
    status: str
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class IssueUpdateSchema(BaseModel):
    status: Literal["open", "confirmed", "suspicious", "false_positive", "resolved"] | None = None


class TaskStats(BaseModel):
    issues_by_type: dict[str, int]


class ProjectSchema(BaseModel):
    id: str
    name: str
    description: str | None = None
    source_type: str | None = None
    repository_url: str | None = None
    repository_type: str | None = None
    default_branch: str | None = None
    programming_languages: str | None = None
    owner_id: str
    is_active: bool
    created_at: datetime
    updated_at: datetime | None = None

    class Config:
        from_attributes = True


class AuditTaskSchema(BaseModel):
    id: str
    project_id: str
    task_type: str
    status: str
    branch_name: str | None = None
    exclude_patterns: str | None = None
    scan_config: str | None = None
    total_files: int = 0
    scanned_files: int = 0
    total_lines: int = 0
    issues_count: int = 0
    quality_score: float = 0.0
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_by: str
    created_at: datetime
    project: ProjectSchema | None = None

    class Config:
        from_attributes = True


@router.get("/", response_model=list[AuditTaskSchema])
async def list_tasks(
    project_id: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
    scope: Annotated[Literal["mine", "all"], Query()] = "all",
) -> Any:
    """List tasks in accessible projects."""
    projects = select(Project.id).where(accessible_projects_filter(current_user, scope=scope))
    query = (
        select(AuditTask)
        .options(selectinload(AuditTask.project))
        .where(AuditTask.project_id.in_(projects))
    )
    if project_id:
        query = query.where(AuditTask.project_id == project_id)
    query = query.order_by(AuditTask.created_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/stats", response_model=TaskStats)
async def get_task_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> TaskStats:
    # Match both the project scope of list_tasks and the read_task_issues permission.
    counts = await db.execute(
        select(AuditIssue.issue_type, func.count())
        .join(AuditTask, AuditIssue.task_id == AuditTask.id)
        .join(Project, AuditTask.project_id == Project.id)
        .where(accessible_projects_filter(current_user))
        .group_by(AuditIssue.issue_type)
    )
    # Result exposes keys(), so pass its row iterator to dict().
    return TaskStats(issues_by_type=dict(iter(counts)))


@router.get("/{id}", response_model=AuditTaskSchema)
async def read_task(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Get task status by ID.
    """
    result = await db.execute(
        select(AuditTask).options(selectinload(AuditTask.project)).where(AuditTask.id == id)
    )
    task = result.scalars().first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    await require_project_permission(
        db, task.project_id, current_user, ProjectPermission.VIEW, detail="无权查看此任务"
    )

    return task


@router.post("/{id}/cancel")
async def cancel_task(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Cancel a running task.
    """
    result = await db.execute(select(AuditTask).where(AuditTask.id == id).with_for_update())
    task = result.scalars().first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    await require_task_mutation_permission(
        db, task.project_id, task.created_by, current_user, detail="无权取消此任务"
    )

    if task.status not in ["pending", "running"]:
        raise HTTPException(status_code=400, detail="只能取消待处理或运行中的任务")

    # 更新数据库状态
    task.status = "cancelled"
    task.completed_at = datetime.now(UTC)
    await db.commit()

    if task_control.is_active(id):
        task_control.cancel_task(id)
    return {"message": "任务已取消", "task_id": id}


@router.get("/{id}/issues", response_model=list[AuditIssueSchema])
async def read_task_issues(
    id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
    severity: str | None = None,
    issue_type: str | None = None,
    status: str | None = None,
    search: str | None = None,
) -> Any:
    """
    Get issues for a specific task.
    """
    task_result = await db.execute(select(AuditTask).where(AuditTask.id == id))
    task = task_result.scalars().first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    await require_project_permission(
        db, task.project_id, current_user, ProjectPermission.VIEW, detail="无权查看此任务的问题"
    )

    query = select(AuditIssue).where(AuditIssue.task_id == id)
    if severity:
        query = query.where(AuditIssue.severity == severity)
    if issue_type:
        query = query.where(AuditIssue.issue_type == issue_type)
    if status:
        query = query.where(AuditIssue.status == status)
    term = (search or "").strip()
    if term:
        escaped = term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        pattern = f"%{escaped}%"
        query = query.where(
            or_(
                AuditIssue.title.ilike(pattern, escape="\\"),
                AuditIssue.description.ilike(pattern, escape="\\"),
                AuditIssue.file_path.ilike(pattern, escape="\\"),
                AuditIssue.message.ilike(pattern, escape="\\"),
            )
        )
    result = await db.execute(
        query.order_by(AuditIssue.severity.desc(), AuditIssue.created_at.desc())
    )
    return result.scalars().all()


@router.patch("/{task_id}/issues/{issue_id}", response_model=AuditIssueSchema)
async def update_issue(
    task_id: str,
    issue_id: str,
    issue_update: IssueUpdateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    Update issue status (e.g., resolve, mark as false positive).
    """
    result = await db.execute(
        select(AuditIssue)
        .join(AuditTask, AuditTask.id == AuditIssue.task_id)
        .options(contains_eager(AuditIssue.task))
        .where(AuditIssue.id == issue_id, AuditIssue.task_id == task_id)
    )
    issue = result.scalars().first()
    if not issue:
        raise HTTPException(status_code=404, detail="问题不存在")

    await require_project_permission(
        db, issue.task.project_id, current_user, ProjectPermission.TRIAGE
    )
    if issue_update.status:
        issue.status = issue_update.status
        if issue_update.status == "resolved":
            issue.resolved_by = current_user.id
            issue.resolved_at = datetime.now(UTC)

    await db.commit()
    await db.refresh(issue)
    return issue


async def _load_task_report(
    id: str,
    db: AsyncSession,
    current_user: User,
) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    # 获取任务
    result = await db.execute(
        select(AuditTask).options(selectinload(AuditTask.project)).where(AuditTask.id == id)
    )
    task = result.scalars().first()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    await require_project_permission(
        db, task.project_id, current_user, ProjectPermission.VIEW, detail="无权导出此任务报告"
    )

    # 获取问题列表
    issues_result = await db.execute(
        select(AuditIssue)
        .where(AuditIssue.task_id == id)
        .order_by(AuditIssue.severity.desc(), AuditIssue.created_at.desc())
    )
    issues = issues_result.scalars().all()

    # 转换为字典
    task_dict = {
        "id": task.id,
        "status": task.status,
        "branch_name": task.branch_name,
        "total_files": task.total_files,
        "scanned_files": task.scanned_files,
        "total_lines": task.total_lines,
        "issues_count": task.issues_count,
        "quality_score": task.quality_score,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
    }

    issues_list = [
        {
            "title": issue.title,
            "message": issue.message,
            "description": issue.description,
            "severity": issue.severity,
            "issue_type": issue.issue_type,
            "status": issue.status,
            "file_path": issue.file_path,
            "line_number": issue.line_number,
            "column_number": issue.column_number,
            "code_snippet": issue.code_snippet,
            "suggestion": issue.suggestion,
            "ai_explanation": issue.ai_explanation,
        }
        for issue in issues
    ]

    project_name = task.project.name if task.project else "Unknown Project"
    return task_dict, issues_list, project_name


@router.get(
    "/{id}/report/markdown",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {}}}},
)
async def export_task_report_markdown(
    id: str,
    locale: str = "zh",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Response:
    task, issues, project = await _load_task_report(id, db, current_user)
    md_content = ReportGenerator.generate_task_markdown_report(task, issues, project, locale=locale)
    filename = f"audit-report-{id[:8]}.md"
    # Imported task IDs can contain characters which cannot go in a quoted HTTP header.
    encoded_filename = quote(filename, safe="")
    disposition = (
        f'attachment; filename="{filename}"'
        if encoded_filename == filename
        else f"attachment; filename*=UTF-8''{encoded_filename}"
    )
    return Response(
        content=md_content.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": disposition},
    )


@router.get("/{id}/report/pdf")
async def export_task_report_pdf(
    id: str,
    locale: str = "zh",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """Export task audit report as PDF."""
    task_dict, issues_list, project_name = await _load_task_report(id, db, current_user)
    pdf_bytes = ReportGenerator.generate_task_report(
        task_dict, issues_list, project_name, locale=locale
    )

    # 返回 PDF 文件
    filename = f"audit-report-{id[:8]}-{datetime.now(UTC).strftime('%Y%m%d')}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
