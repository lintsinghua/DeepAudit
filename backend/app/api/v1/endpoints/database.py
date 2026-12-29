"""
数据库管理API端点
提供数据导出、导入、清空等功能
"""

import json
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import DateTime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.api import deps
from app.core.encryption import (
    SENSITIVE_LLM_FIELDS,
    SENSITIVE_OTHER_FIELDS,
    encrypt_config,
    protect_embedding_key,
    without_embedding_key,
)
from app.db.session import get_db
from app.models.agent_task import AgentFinding, AgentTask, AuditSastSignal, AuditSlice
from app.models.analysis import InstantAnalysis
from app.models.audit import AuditIssue, AuditTask
from app.models.project import Project, ProjectMember
from app.models.user import User
from app.models.user_config import UserConfig
from app.services.zip_storage import (
    is_valid_project_id,
    stage_project_zip_deletions,
    zip_id_aliases_existing_files,
)

router = APIRouter()

_AgentRow = AgentTask | AuditSlice | AuditSastSignal | AgentFinding


class DatabaseExportResponse(BaseModel):
    """数据库导出响应"""

    export_date: str
    user_id: str
    data: dict[str, Any]

    class Config:
        from_attributes = True


def _export_agent_row(row: _AgentRow) -> dict[str, Any]:
    values = {column.key: getattr(row, column.key) for column in row.__table__.columns}
    return {
        key: value.isoformat() if isinstance(value, datetime) else value
        for key, value in values.items()
    }


def _restore_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="备份中的时间格式无效") from None


def _remapped_backup_id(table: str, parent_id: str, row_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, json.dumps([table, parent_id, row_id])))


def _validate_agent_id(row_id: Any, detail: str = "无效的 Agent 记录 ID") -> str:
    if not is_valid_project_id(row_id) or len(row_id) > 36:
        raise HTTPException(status_code=400, detail=detail)
    return row_id


async def _restore_agent_row(
    db: AsyncSession,
    model: type[_AgentRow],
    record: dict[str, Any],
    parent_field: str,
    parent_id: str,
    **foreign_keys: Any,
) -> tuple[str, bool]:
    """Merge by ID within a parent. A collision in another parent gets its own stable ID."""
    row_id = record.get("id")
    if row_id is None:
        row_id = str(uuid4())
    else:
        row_id = _validate_agent_id(row_id)
    existing = await db.get(model, row_id)
    if existing is not None and getattr(existing, parent_field) != parent_id:
        row_id = _remapped_backup_id(model.__tablename__, parent_id, row_id)
        existing = await db.get(model, row_id)
        if existing is not None and getattr(existing, parent_field) != parent_id:
            raise HTTPException(status_code=409, detail="Agent 记录 ID 冲突")
    if existing is not None:
        return row_id, False

    # Only scoped IDs supplied by the importer can become foreign keys.
    values: dict[str, Any] = {"id": row_id, parent_field: parent_id, **foreign_keys}
    for column in model.__table__.columns:
        if column.primary_key or column.foreign_keys or column.key in values:
            continue
        if column.key not in record:
            if not column.nullable and column.default is None and column.server_default is None:
                raise HTTPException(status_code=400, detail=f"备份中缺少必填字段 {column.key}")
            continue
        value = record[column.key]
        if value is None and not column.nullable:
            raise HTTPException(status_code=400, detail=f"备份中的字段 {column.key} 不能为空")
        values[column.key] = (
            _restore_timestamp(value) if isinstance(column.type, DateTime) else value
        )
    if model is AgentTask and isinstance(values.get("audit_plan"), dict):
        plan = dict(values["audit_plan"])
        for runtime_key in (
            "triggered_by",
            "resume_requested",
            "requested_checkpoint_id",
            "run_id",
        ):
            plan.pop(runtime_key, None)
        values["audit_plan"] = plan
    # A Core INSERT preserves explicit NULLs, including unlimited task budgets with ORM defaults.
    await db.execute(model.__table__.insert().values(**values))
    return row_id, True


async def _owned_import_project(db: AsyncSession, project_id: str, owner_id: str) -> Project:
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=400, detail="找不到 Agent 任务所属的项目")
    if project.owner_id != owner_id:
        raise HTTPException(status_code=403, detail="无权向此项目导入 Agent 数据")
    return project


async def _resolve_import_task_id(
    db: AsyncSession,
    original_id: str,
    task_ids: dict[str, str],
    owner_id: str,
    missing_detail: str,
) -> str:
    task_id = task_ids.get(original_id)
    if task_id is None:
        task = await db.get(AgentTask, original_id)
        if task is None:
            raise HTTPException(status_code=400, detail=missing_detail)
        await _owned_import_project(db, task.project_id, owner_id)
        task_id = task_ids[original_id] = task.id
    return task_id


async def _resolve_scoped_target_id(
    db: AsyncSession,
    model: type[AuditSlice | AuditSastSignal | AgentFinding],
    raw_ref_id: Any,
    remapped_ids: dict[str, str],
    task_id: str,
) -> str | None:
    if raw_ref_id is None:
        return None
    ref_id = _validate_agent_id(raw_ref_id)
    target = await db.get(model, remapped_ids.get(ref_id, ref_id))
    if target is None:
        return None
    if target.task_id != task_id:
        raise HTTPException(status_code=403, detail="无权关联其他任务的数据")
    return target.id


async def _import_agent_records(
    db: AsyncSession, data: dict[str, Any], project_ids: dict[str, str], owner_id: str
) -> dict[str, int]:
    for section, parent in (
        ("agent_tasks", "project_id"),
        ("audit_slices", "task_id"),
        ("audit_sast_signals", "task_id"),
        ("agent_findings", "task_id"),
    ):
        rows = data.get(section, [])
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or not is_valid_project_id(row.get(parent)) for row in rows
        ):
            raise HTTPException(status_code=400, detail=f"无效的备份记录 {section}")

    counts = {
        "agent_tasks": 0,
        "audit_slices": 0,
        "audit_sast_signals": 0,
        "agent_findings": 0,
    }
    task_ids: dict[str, str] = {}
    for record in data.get("agent_tasks", []):
        project_id = record["project_id"]
        project = await _owned_import_project(db, project_ids.get(project_id, project_id), owner_id)
        task_id, inserted = await _restore_agent_row(
            db,
            AgentTask,
            record,
            "project_id",
            project.id,
            created_by=owner_id,
        )
        original_id = record.get("id")
        if original_id is not None and task_ids.setdefault(original_id, task_id) != task_id:
            raise HTTPException(status_code=400, detail="备份中的 Agent 任务 ID 重复")
        counts["agent_tasks"] += inserted

    slice_ids: dict[str, str] = {}
    for record in data.get("audit_slices", []):
        task_id = await _resolve_import_task_id(
            db, record["task_id"], task_ids, owner_id, "找不到审计切片所属的任务"
        )
        slice_id, inserted = await _restore_agent_row(db, AuditSlice, record, "task_id", task_id)
        original_id = record.get("id")
        if original_id is not None and slice_ids.setdefault(original_id, slice_id) != slice_id:
            raise HTTPException(status_code=400, detail="备份中的审计切片 ID 重复")
        counts["audit_slices"] += inserted

    signal_ids: dict[str, str] = {}
    pending_signal_links: list[tuple[str, str, Any, bool]] = []
    for record in data.get("audit_sast_signals", []):
        task_id = await _resolve_import_task_id(
            db, record["task_id"], task_ids, owner_id, "找不到 SAST 信号所属的任务"
        )
        signal_id, inserted = await _restore_agent_row(
            db,
            AuditSastSignal,
            record,
            "task_id",
            task_id,
            linked_finding_id=None,
        )
        original_id = record.get("id")
        if original_id is not None and signal_ids.setdefault(original_id, signal_id) != signal_id:
            raise HTTPException(status_code=400, detail="备份中的 SAST 信号 ID 重复")
        if record.get("linked_finding_id") is not None:
            pending_signal_links.append((signal_id, task_id, record["linked_finding_id"], inserted))
        counts["audit_sast_signals"] += inserted

    finding_ids: dict[str, str] = {}
    for record in data.get("agent_findings", []):
        task_id = await _resolve_import_task_id(
            db, record["task_id"], task_ids, owner_id, "找不到 Agent 发现所属的任务"
        )
        links: dict[str, str] = {}
        for field, model, id_map in (
            ("slice_id", AuditSlice, slice_ids),
            ("signal_id", AuditSastSignal, signal_ids),
        ):
            target_id = await _resolve_scoped_target_id(
                db, model, record.get(field), id_map, task_id
            )
            if target_id is not None:
                links[field] = target_id
        finding_id, inserted = await _restore_agent_row(
            db, AgentFinding, record, "task_id", task_id, **links
        )
        original_id = record.get("id")
        if (
            original_id is not None
            and finding_ids.setdefault(original_id, finding_id) != finding_id
        ):
            raise HTTPException(status_code=400, detail="备份中的 Agent 发现 ID 重复")
        counts["agent_findings"] += inserted

    updated_signals = False
    for signal_id, task_id, raw_finding_id, inserted in pending_signal_links:
        target_id = await _resolve_scoped_target_id(
            db, AgentFinding, raw_finding_id, finding_ids, task_id
        )
        if inserted and target_id is not None:
            signal = await db.get(AuditSastSignal, signal_id)
            if signal is not None:
                signal.linked_finding_id = target_id
                updated_signals = True
    if updated_signals:
        await db.flush()

    return counts


@router.get("/export", response_model=DatabaseExportResponse)
async def export_database(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    导出当前用户的所有数据
    包括：项目、任务、问题、即时分析、用户配置
    """
    try:
        # 1. 获取用户的所有项目
        projects_result = await db.execute(
            select(Project)
            .where(Project.owner_id == current_user.id)
            .options(
                selectinload(Project.agent_tasks).selectinload(AgentTask.findings),
                selectinload(Project.agent_tasks).selectinload(AgentTask.slices),
                selectinload(Project.agent_tasks).selectinload(AgentTask.sast_signals),
            )
        )
        projects = projects_result.scalars().all()
        agent_tasks = [task for project in projects for task in project.agent_tasks]

        # 2. 获取用户的所有任务
        tasks_result = await db.execute(
            select(AuditTask)
            .where(AuditTask.created_by == current_user.id)
            .options(selectinload(AuditTask.issues))
        )
        tasks = tasks_result.scalars().all()

        # 3. 获取用户的所有问题（通过任务关联）
        task_ids = [task.id for task in tasks]
        issues = []
        if task_ids:
            issues_result = await db.execute(
                select(AuditIssue).where(AuditIssue.task_id.in_(task_ids))
            )
            issues = issues_result.scalars().all()

        # 4. 获取用户的即时分析记录
        analyses_result = await db.execute(
            select(InstantAnalysis).where(InstantAnalysis.user_id == current_user.id)
        )
        analyses = analyses_result.scalars().all()

        # 5. 获取用户的配置
        config_result = await db.execute(
            select(UserConfig).where(UserConfig.user_id == current_user.id)
        )
        config = config_result.scalar_one_or_none()

        # 6. 获取用户参与的项目（作为成员）
        members_result = await db.execute(
            select(ProjectMember)
            .where(ProjectMember.user_id == current_user.id)
            .options(selectinload(ProjectMember.project))
        )
        members = members_result.scalars().all()

        # 7. 构建导出数据
        export_data = {
            "version": "2.0",
            "export_date": datetime.now(UTC).isoformat(),
            "user": {
                "id": current_user.id,
                "email": current_user.email,
                "full_name": current_user.full_name,
            },
            "projects": [
                {
                    "id": p.id,
                    "name": p.name,
                    "description": p.description,
                    "source_type": p.source_type,
                    "repository_url": p.repository_url,
                    "repository_type": p.repository_type,
                    "default_branch": p.default_branch,
                    "programming_languages": json.loads(p.programming_languages)
                    if p.programming_languages
                    else [],
                    "is_active": p.is_active,
                    "created_at": p.created_at.isoformat() if p.created_at else None,
                    "updated_at": p.updated_at.isoformat() if p.updated_at else None,
                }
                for p in projects
            ],
            "tasks": [
                {
                    "id": t.id,
                    "project_id": t.project_id,
                    "task_type": t.task_type,
                    "status": t.status,
                    "branch_name": t.branch_name,
                    "exclude_patterns": json.loads(t.exclude_patterns)
                    if t.exclude_patterns
                    else [],
                    "total_files": t.total_files,
                    "scanned_files": t.scanned_files,
                    "total_lines": t.total_lines,
                    "issues_count": t.issues_count,
                    "quality_score": t.quality_score,
                    "started_at": t.started_at.isoformat() if t.started_at else None,
                    "completed_at": t.completed_at.isoformat() if t.completed_at else None,
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                }
                for t in tasks
            ],
            "issues": [
                {
                    "id": i.id,
                    "task_id": i.task_id,
                    "file_path": i.file_path,
                    "line_number": i.line_number,
                    "column_number": i.column_number,
                    "issue_type": i.issue_type,
                    "severity": i.severity,
                    "title": i.title,
                    "message": i.message,
                    "description": i.description,
                    "suggestion": i.suggestion,
                    "code_snippet": i.code_snippet,
                    "ai_explanation": i.ai_explanation,
                    "status": i.status,
                    "created_at": i.created_at.isoformat() if i.created_at else None,
                }
                for i in issues
            ],
            "agent_tasks": [_export_agent_row(task) for task in agent_tasks],
            "audit_slices": [
                _export_agent_row(audit_slice)
                for task in agent_tasks
                for audit_slice in task.slices
            ],
            "audit_sast_signals": [
                _export_agent_row(signal) for task in agent_tasks for signal in task.sast_signals
            ],
            "agent_findings": [
                _export_agent_row(finding) for task in agent_tasks for finding in task.findings
            ],
            "instant_analyses": [
                {
                    "id": a.id,
                    "language": a.language,
                    "analysis_result": json.loads(a.analysis_result) if a.analysis_result else {},
                    "issues_count": a.issues_count,
                    "quality_score": a.quality_score,
                    "analysis_time": a.analysis_time,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                }
                for a in analyses
            ],
            "user_config": {
                "llm_config": json.loads(config.llm_config) if config and config.llm_config else {},
                "other_config": without_embedding_key(json.loads(config.other_config))
                if config and config.other_config
                else {},
            }
            if config
            else {},
            "project_members": [
                {
                    "id": m.id,
                    "project_id": m.project_id,
                    "role": m.role,
                    "permissions": json.loads(m.permissions) if m.permissions else {},
                    "joined_at": m.joined_at.isoformat() if m.joined_at else None,
                }
                for m in members
            ],
        }

        return DatabaseExportResponse(
            export_date=export_data["export_date"], user_id=current_user.id, data=export_data
        )

    except Exception as e:
        print(f"导出数据失败: {e}")
        raise HTTPException(status_code=500, detail=f"导出数据失败: {str(e)}") from e


@router.post("/import")
async def import_database(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    从 JSON 文件导入数据
    注意：导入会合并数据，不会删除现有数据
    """
    try:
        # 读取文件内容
        content = await file.read()
        import_data = json.loads(content.decode("utf-8"))

        if not isinstance(import_data, dict) or not isinstance(import_data.get("data"), dict):
            raise HTTPException(status_code=400, detail="无效的导入文件格式")

        data = import_data["data"]
        if data.get("version", "1.0") not in ("1.0", "1.0.0", "2.0"):
            raise HTTPException(status_code=400, detail="不支持的备份版本")

        # 验证用户ID（只能导入自己的数据）
        if data.get("user", {}).get("id") != current_user.id:
            raise HTTPException(status_code=403, detail="只能导入自己的数据")

        imported_count = {
            "projects": 0,
            "tasks": 0,
            "issues": 0,
            "analyses": 0,
            "config": 0,
        }

        # 1. 导入项目（跳过已存在的）
        new_projects = []
        remapped_ids = {}
        if "projects" in data:
            for p_data in data["projects"]:
                original_id = p_data.get("id")
                if original_id is not None and not is_valid_project_id(original_id):
                    raise HTTPException(status_code=400, detail="无效的项目 ID")
                project_id = remapped_ids.get(original_id, original_id)
                existing = await db.get(Project, project_id) if project_id is not None else None
                if project_id and (
                    (existing is None and zip_id_aliases_existing_files(project_id))
                    or (
                        data.get("version") == "2.0"
                        and existing is not None
                        and existing.owner_id != current_user.id
                    )
                ):
                    project_id = _remapped_backup_id("projects", current_user.id, original_id)
                    remapped_ids[original_id] = project_id
                    existing = await db.get(Project, project_id)
                    if (existing is not None and existing.owner_id != current_user.id) or (
                        existing is None and zip_id_aliases_existing_files(project_id)
                    ):
                        raise HTTPException(status_code=409, detail="导入项目 ID 冲突")
                if not existing:
                    project = Project(
                        id=project_id,
                        name=p_data.get("name"),
                        description=p_data.get("description"),
                        source_type=p_data.get("source_type", "repository"),
                        repository_url=p_data.get("repository_url"),
                        repository_type=p_data.get("repository_type"),
                        default_branch=p_data.get("default_branch"),
                        programming_languages=json.dumps(p_data.get("programming_languages", [])),
                        owner_id=current_user.id,
                        created_at=_restore_timestamp(p_data.get("created_at")),
                        updated_at=_restore_timestamp(p_data.get("updated_at")),
                        is_active=p_data.get("is_active", True)
                        if "is_active" in p_data
                        else (p_data.get("status") != "inactive" if "status" in p_data else True),
                    )
                    db.add(project)
                    new_projects.append(project)
                    imported_count["projects"] += 1

        await db.flush()

        # 2. 导入任务（需要先有项目）
        if "tasks" in data:
            for t_data in data["tasks"]:
                existing = await db.get(AuditTask, t_data.get("id"))
                if not existing:
                    # 检查项目是否存在
                    original_id = t_data.get("project_id")
                    project = await db.get(Project, remapped_ids.get(original_id, original_id))
                    if project and project.owner_id != current_user.id:
                        raise HTTPException(status_code=403, detail="无权向此项目导入任务")
                    if project:
                        task = AuditTask(
                            id=t_data.get("id"),
                            project_id=project.id,
                            created_by=current_user.id,
                            task_type=t_data.get("task_type"),
                            status=t_data.get("status", "pending"),
                            branch_name=t_data.get("branch_name"),
                            exclude_patterns=json.dumps(t_data.get("exclude_patterns", [])),
                            scan_config=json.dumps(t_data.get("scan_config", {})),
                            total_files=t_data.get("total_files", 0),
                            scanned_files=t_data.get("scanned_files", 0),
                            total_lines=t_data.get("total_lines", 0),
                            issues_count=t_data.get("issues_count", 0),
                            quality_score=t_data.get("quality_score", 0.0),
                        )
                        db.add(task)
                        imported_count["tasks"] += 1

        await db.flush()

        # 3. 导入问题（需要先有任务）
        if "issues" in data:
            for i_data in data["issues"]:
                existing = await db.get(AuditIssue, i_data.get("id"))
                if not existing:
                    # 检查任务是否存在
                    task = await db.get(AuditTask, i_data.get("task_id"))
                    if task:
                        project = await db.get(Project, task.project_id)
                        if (
                            task.created_by != current_user.id
                            or not project
                            or project.owner_id != current_user.id
                        ):
                            raise HTTPException(status_code=403, detail="无权向此任务导入问题")
                        issue = AuditIssue(
                            id=i_data.get("id"),
                            task_id=i_data.get("task_id"),
                            file_path=i_data.get("file_path"),
                            line_number=i_data.get("line_number"),
                            column_number=i_data.get("column_number"),
                            issue_type=i_data.get("issue_type"),
                            severity=i_data.get("severity"),
                            title=i_data.get("title"),
                            message=i_data.get("message"),
                            description=i_data.get("description"),
                            suggestion=i_data.get("suggestion"),
                            code_snippet=i_data.get("code_snippet"),
                            ai_explanation=i_data.get("ai_explanation"),
                            status=i_data.get("status", "open"),
                        )
                        db.add(issue)
                        imported_count["issues"] += 1

        await db.flush()

        imported_count.update(await _import_agent_records(db, data, remapped_ids, current_user.id))

        # 4. 导入即时分析
        if "instant_analyses" in data:
            for a_data in data["instant_analyses"]:
                existing = await db.get(InstantAnalysis, a_data.get("id"))
                if not existing:
                    analysis = InstantAnalysis(
                        id=a_data.get("id"),
                        user_id=current_user.id,
                        language=a_data.get("language"),
                        code_content="",
                        analysis_result=json.dumps(a_data.get("analysis_result", {})),
                        issues_count=a_data.get("issues_count", 0),
                        quality_score=a_data.get("quality_score", 0.0),
                        analysis_time=a_data.get("analysis_time", 0.0),
                        created_at=_restore_timestamp(a_data.get("created_at")),
                    )
                    db.add(analysis)
                    imported_count["analyses"] += 1

        await db.flush()

        # 5. 导入用户配置（合并）
        if "user_config" in data and data["user_config"]:
            config_result = await db.execute(
                select(UserConfig).where(UserConfig.user_id == current_user.id)
            )
            config = config_result.scalar_one_or_none()

            if not config:
                config = UserConfig(user_id=current_user.id)
                db.add(config)
            existing_llm = json.loads(config.llm_config or "{}")
            existing_other = json.loads(config.other_config or "{}")
            incoming_llm = data["user_config"].get("llm_config", {})
            incoming_other = data["user_config"].get("other_config", {})
            if not isinstance(incoming_llm, dict) or not isinstance(incoming_other, dict):
                raise HTTPException(status_code=400, detail="备份中的用户配置无效")
            existing_llm.update(incoming_llm)
            saved = existing_other.get("embedding_config") or {}
            incoming = incoming_other.get("embedding_config")
            if (
                isinstance(incoming, dict)
                and "api_key" not in incoming
                and incoming.get("provider") == saved.get("provider")
                and incoming.get("base_url") == saved.get("base_url")
                and saved.get("api_key")
            ):
                incoming["api_key"] = saved["api_key"]
            existing_other.update(incoming_other)
            config.llm_config = json.dumps(
                encrypt_config(existing_llm, SENSITIVE_LLM_FIELDS, accept_encrypted=True)
            )
            config.other_config = json.dumps(
                encrypt_config(
                    protect_embedding_key(existing_other),
                    SENSITIVE_OTHER_FIELDS,
                    accept_encrypted=True,
                )
            )

            imported_count["config"] = 1

        # The flushed inserts reserve these IDs. The backup contains no ZIP bytes.
        with stage_project_zip_deletions(project.id for project in new_projects):
            await db.commit()

        return {"message": "数据导入成功", "imported": imported_count}

    except json.JSONDecodeError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="无效的 JSON 文件格式") from None
    except InvalidToken:
        await db.rollback()
        raise HTTPException(
            status_code=400, detail="无法解密备份中的凭据，请检查加密密钥"
        ) from None
    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=500, detail="导入数据失败") from None


@router.delete("/clear")
async def clear_database(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    清空当前用户的所有数据
    注意：此操作不可恢复，请谨慎使用
    """
    try:
        deleted_count = {
            "projects": 0,
            "tasks": 0,
            "issues": 0,
            "analyses": 0,
            "config": 0,
        }

        # 1. 删除用户的所有问题（通过任务）
        tasks_result = await db.execute(
            select(AuditTask).where(AuditTask.created_by == current_user.id)
        )
        tasks = tasks_result.scalars().all()
        task_ids = [task.id for task in tasks]

        if task_ids:
            issues_result = await db.execute(
                select(AuditIssue).where(AuditIssue.task_id.in_(task_ids))
            )
            issues = issues_result.scalars().all()
            for issue in issues:
                await db.delete(issue)
            deleted_count["issues"] = len(issues)

        # 2. 删除用户的所有任务
        for task in tasks:
            await db.delete(task)
        deleted_count["tasks"] = len(tasks)

        # 3. 删除用户的所有项目
        projects_result = await db.execute(
            select(Project).where(Project.owner_id == current_user.id).with_for_update()
        )
        projects = projects_result.scalars().all()
        project_ids = [project.id for project in projects]
        for project in projects:
            await db.delete(project)
        deleted_count["projects"] = len(projects)

        # 4. 删除用户的即时分析
        analyses_result = await db.execute(
            select(InstantAnalysis).where(InstantAnalysis.user_id == current_user.id)
        )
        analyses = analyses_result.scalars().all()
        for analysis in analyses:
            await db.delete(analysis)
        deleted_count["analyses"] = len(analyses)

        # 5. 删除用户配置
        config_result = await db.execute(
            select(UserConfig).where(UserConfig.user_id == current_user.id)
        )
        config = config_result.scalar_one_or_none()
        if config:
            await db.delete(config)
            deleted_count["config"] = 1

        # 6. 删除用户的项目成员关系（作为成员）
        members_result = await db.execute(
            select(ProjectMember).where(ProjectMember.user_id == current_user.id)
        )
        members = members_result.scalars().all()
        for member in members:
            await db.delete(member)

        await db.flush()
        with stage_project_zip_deletions(project_ids):
            await db.commit()

        return {"message": "数据已清空", "deleted": deleted_count}

    except Exception as e:
        print(f"清空数据失败: {e}")
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"清空数据失败: {str(e)}") from e


class DatabaseStatsResponse(BaseModel):
    """数据库统计信息响应"""

    total_projects: int
    active_projects: int
    total_tasks: int
    completed_tasks: int
    pending_tasks: int
    running_tasks: int
    failed_tasks: int
    total_issues: int
    open_issues: int
    resolved_issues: int
    critical_issues: int
    high_issues: int
    medium_issues: int
    low_issues: int
    total_analyses: int
    total_members: int
    has_config: bool


@router.get("/stats", response_model=DatabaseStatsResponse)
async def get_database_stats(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    获取当前用户的数据库统计信息
    """
    try:
        # 1. 项目统计
        projects_result = await db.execute(
            select(Project).where(Project.owner_id == current_user.id)
        )
        projects = projects_result.scalars().all()
        total_projects = len(projects)
        active_projects = len([p for p in projects if p.is_active])

        # 2. 任务统计
        tasks_result = await db.execute(
            select(AuditTask).where(AuditTask.created_by == current_user.id)
        )
        tasks = tasks_result.scalars().all()
        total_tasks = len(tasks)
        completed_tasks = len([t for t in tasks if t.status == "completed"])
        pending_tasks = len([t for t in tasks if t.status == "pending"])
        running_tasks = len([t for t in tasks if t.status == "running"])
        failed_tasks = len([t for t in tasks if t.status == "failed"])

        # 3. 问题统计
        task_ids = [task.id for task in tasks]
        total_issues = 0
        open_issues = 0
        resolved_issues = 0
        critical_issues = 0
        high_issues = 0
        medium_issues = 0
        low_issues = 0

        if task_ids:
            issues_result = await db.execute(
                select(AuditIssue).where(AuditIssue.task_id.in_(task_ids))
            )
            issues = issues_result.scalars().all()
            total_issues = len(issues)
            open_issues = len([i for i in issues if i.status == "open"])
            resolved_issues = len([i for i in issues if i.status == "resolved"])
            critical_issues = len([i for i in issues if i.severity == "critical"])
            high_issues = len([i for i in issues if i.severity == "high"])
            medium_issues = len([i for i in issues if i.severity == "medium"])
            low_issues = len([i for i in issues if i.severity == "low"])

        # 4. 即时分析统计
        analyses_result = await db.execute(
            select(InstantAnalysis).where(InstantAnalysis.user_id == current_user.id)
        )
        analyses = analyses_result.scalars().all()
        total_analyses = len(analyses)

        # 5. 项目成员统计
        members_result = await db.execute(
            select(ProjectMember).where(ProjectMember.user_id == current_user.id)
        )
        members = members_result.scalars().all()
        total_members = len(members)

        # 6. 配置检查
        config_result = await db.execute(
            select(UserConfig).where(UserConfig.user_id == current_user.id)
        )
        has_config = config_result.scalar_one_or_none() is not None

        return DatabaseStatsResponse(
            total_projects=total_projects,
            active_projects=active_projects,
            total_tasks=total_tasks,
            completed_tasks=completed_tasks,
            pending_tasks=pending_tasks,
            running_tasks=running_tasks,
            failed_tasks=failed_tasks,
            total_issues=total_issues,
            open_issues=open_issues,
            resolved_issues=resolved_issues,
            critical_issues=critical_issues,
            high_issues=high_issues,
            medium_issues=medium_issues,
            low_issues=low_issues,
            total_analyses=total_analyses,
            total_members=total_members,
            has_config=has_config,
        )

    except Exception as e:
        print(f"获取统计信息失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取统计信息失败: {str(e)}") from e


class DatabaseHealthResponse(BaseModel):
    """数据库健康检查响应"""

    status: str  # healthy, warning, error
    database_connected: bool
    total_records: int
    last_backup_date: str | None
    issues: list[str]
    warnings: list[str]


@router.get("/health", response_model=DatabaseHealthResponse)
async def check_database_health(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    """
    检查数据库健康状态
    """
    try:
        issues = []
        warnings = []
        database_connected = True
        total_records = 0
        last_backup_date = None

        # 1. 检查数据库连接
        try:
            await db.execute(select(1))
        except Exception as e:
            database_connected = False
            issues.append(f"数据库连接失败: {str(e)}")

        if database_connected:
            # 2. 统计总记录数
            try:
                projects_count = len(
                    (await db.execute(select(Project).where(Project.owner_id == current_user.id)))
                    .scalars()
                    .all()
                )

                tasks_count = len(
                    (
                        await db.execute(
                            select(AuditTask).where(AuditTask.created_by == current_user.id)
                        )
                    )
                    .scalars()
                    .all()
                )

                analyses_count = len(
                    (
                        await db.execute(
                            select(InstantAnalysis).where(
                                InstantAnalysis.user_id == current_user.id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )

                total_records = projects_count + tasks_count + analyses_count
            except Exception as e:
                warnings.append(f"统计记录数时出错: {str(e)}")

            # 3. 检查数据完整性
            try:
                # 检查孤立的任务（项目不存在）
                tasks_result = await db.execute(
                    select(AuditTask).where(AuditTask.created_by == current_user.id)
                )
                tasks = tasks_result.scalars().all()
                orphan_tasks = 0
                for task in tasks:
                    project = await db.get(Project, task.project_id)
                    if not project:
                        orphan_tasks += 1

                if orphan_tasks > 0:
                    warnings.append(f"发现 {orphan_tasks} 个孤立任务（关联的项目不存在）")

                # 检查孤立的问题（任务不存在）
                if tasks:
                    task_ids = [task.id for task in tasks]
                    issues_result = await db.execute(
                        select(AuditIssue).where(AuditIssue.task_id.in_(task_ids))
                    )
                    issues_list = issues_result.scalars().all()
                    orphan_issues = 0
                    for issue in issues_list:
                        task = await db.get(AuditTask, issue.task_id)
                        if not task:
                            orphan_issues += 1

                    if orphan_issues > 0:
                        warnings.append(f"发现 {orphan_issues} 个孤立问题（关联的任务不存在）")
            except Exception as e:
                warnings.append(f"数据完整性检查时出错: {str(e)}")

        # 4. 确定健康状态
        if not database_connected or issues:
            status = "error"
        elif warnings:
            status = "warning"
        else:
            status = "healthy"

        return DatabaseHealthResponse(
            status=status,
            database_connected=database_connected,
            total_records=total_records,
            last_backup_date=last_backup_date,
            issues=issues,
            warnings=warnings,
        )

    except Exception as e:
        print(f"健康检查失败: {e}")
        raise HTTPException(status_code=500, detail=f"健康检查失败: {str(e)}") from e
