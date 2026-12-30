"""DeepAudit Agent v2 Audit Tasks REST & SSE API (with read-only legacy v1 compatibility)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import AliasChoices, AliasPath, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Select, case, func, null, select, true, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.api import deps
from app.core.permissions import (
    ProjectPermission,
    accessible_projects_filter,
    require_project_permission,
    require_task_mutation_permission,
)
from app.db.session import async_session_factory, get_db
from app.models.agent_task import (
    AgentCheckpoint,
    AgentEvent,
    AgentFinding,
    AgentTask,
    AgentTaskPhase,
    AgentTaskStatus,
    AgentTreeNode,
    AuditBlackboardNote,
    AuditProfile,
    AuditSastSignal,
    AuditSlice,
    CriticVerdict,
    EngineMode,
    FindingStatus,
    VerificationTier,
)
from app.models.project import Project
from app.models.user import User
from app.services.audit_engine.persistence import (
    _TERMINAL_EVENTS,
    _cancel_events,
    _running_asyncio_tasks,
    build_json_report,
    build_markdown_report,
    build_sarif_report,
    get_task_bus,
    is_task_cancelled,
    locked_run_task,
    project_source_target,
    request_task_cancel,
    run_v2_task_worker,
    runtime_event_to_sse_dict,
    stream_activity_log,
    task_timeout_seconds,
    worker_identity,
)
from app.services.audit_engine.workspace_loader import (
    load_project_workspace,
    validate_branch_name,
    validate_git_url,
)
from app.services.git_ssh_service import run_git_clone

logger = logging.getLogger(__name__)
router = APIRouter()

_EVENT_REPLAY_BATCH_SIZE = 500
_scheduled_run_id: ContextVar[str | None] = ContextVar("scheduled_audit_run_id", default=None)

_TERMINAL_TASK_STATUSES = {
    AgentTaskStatus.COMPLETED,
    AgentTaskStatus.FAILED,
    AgentTaskStatus.CANCELLED,
}

_VALID_FINDING_STATUSES = {
    FindingStatus.NEW,
    FindingStatus.ANALYZING,
    FindingStatus.VERIFIED,
    FindingStatus.FALSE_POSITIVE,
    FindingStatus.NEEDS_REVIEW,
    FindingStatus.FIXED,
    FindingStatus.WONT_FIX,
    FindingStatus.DUPLICATE,
    "confirmed",
    "ignored",
    "rejected_fp",
}


# ============ Schemas ============


class AgentTaskCreate(BaseModel):
    project_id: str = Field(..., description="项目 ID")
    name: str | None = Field(None, description="任务名称")
    description: str | None = Field(None, description="任务描述")
    engine_mode: Literal["standard", "deep_joern", "deep_codeql"] = EngineMode.STANDARD
    audit_profile: Literal["quick", "standard", "deep"] | None = AuditProfile.DEEP
    max_concurrency: int = Field(6, ge=1, le=16)
    audit_scope: dict[str, Any] | None = None
    target_vulnerabilities: list[str] | None = None
    verification_level: str = Field("sandbox")
    branch_name: str | None = None
    exclude_patterns: list[str] | None = None
    target_files: list[str] | None = None
    max_iterations: int = Field(50, ge=1, le=200)
    token_budget: int | None = Field(None, ge=0)
    timeout_seconds: int | None = Field(None, ge=0, le=86400)

    @field_validator("audit_profile")
    @classmethod
    def default_profile(cls, value):
        return value or AuditProfile.DEEP


class AgentTaskResumeRequest(BaseModel):
    checkpoint_id: str | None = None
    token_budget: int | None = Field(None, ge=0)
    additional_token_budget: int | None = Field(None, ge=1000)
    timeout_seconds: int | None = Field(None, ge=0, le=86400)


class AgentTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    created_by: str | None = None
    name: str | None = None
    description: str | None = None
    task_type: str = "agent_audit"
    status: str
    current_phase: str | None = None
    current_step: str | None = None
    engine_version: str = "v2"
    engine_mode: str = EngineMode.STANDARD
    audit_profile: str = AuditProfile.STANDARD
    max_concurrency: int = 6
    token_budget: int | None = None
    timeout_seconds: int | None = None
    repo_stats: dict[str, Any] | None = None
    attack_surface_summary: dict[str, Any] | None = None
    slices_total: int = 0
    slices_completed: int = 0
    signals_total: int = 0
    signals_triaged: int = 0
    findings_rejected_fp: int = 0
    tokens_prompt: int = 0
    tokens_completion: int = 0
    tokens_cached: int = 0
    estimated_cost_usd: float | None = None
    total_files: int = 0
    indexed_files: int = 0
    analyzed_files: int = 0
    files_with_findings: int = 0
    total_chunks: int = 0
    findings_count: int = 0
    verified_count: int = 0
    false_positive_count: int = 0
    total_iterations: int = 0
    tool_calls_count: int = 0
    tokens_used: int = 0
    critical_count: int = 0
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    quality_score: float = 0.0
    security_score: float | None = None
    progress_percentage: float = 0.0
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    active_duration_ms: int | None = Field(
        None,
        validation_alias=AliasChoices(
            "active_duration_ms", AliasPath("audit_plan", "active_duration_ms")
        ),
    )
    run_started_at: datetime | None = Field(
        None,
        validation_alias=AliasChoices("run_started_at", AliasPath("audit_plan", "run_started_at")),
        description="UTC anchor for advancing active_duration_ms between running snapshots.",
    )
    audit_scope: dict[str, Any] | None = None
    target_vulnerabilities: list[str] | None = None
    verification_level: str | None = None
    exclude_patterns: list[str] | None = None
    target_files: list[str] | None = None
    error_message: str | None = None


class AgentFindingResponse(BaseModel):
    id: str
    candidate_id: str | None = None
    task_id: str
    vulnerability_type: str
    severity: str
    title: str
    description: str | None = None
    file_path: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    code_snippet: str | None = None
    status: str = FindingStatus.NEW
    is_verified: bool = False
    has_poc: bool = False
    poc_code: str | None = None
    suggestion: str | None = None
    fix_code: str | None = None
    ai_explanation: str | None = None
    ai_confidence: float | None = None
    cwe_id: str | None = None
    original_severity: str | None = None
    evidence_chain: list[dict[str, Any]] | None = None
    hard_gate_passed: bool | None = None
    critic_verdict: str | None = None
    critic_confidence: float | None = None
    critic_reasoning: str | None = None
    counter_evidence: list[dict[str, Any]] | None = None
    attack_preconditions: str | None = None
    verification_tier: str = VerificationTier.UNVERIFIED
    poc_output: str | None = None
    poc_steps: list[str] | None = None
    slice_id: str | None = None
    signal_id: str | None = None
    fix_description: str | None = None
    created_at: datetime


class FindingUpdateRequest(BaseModel):
    status: str


class AuditSliceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    slice_key: str
    slice_type: str
    title: str
    priority: str
    target_files: list[str] = Field(default_factory=list)
    entry_points: list[str] = Field(default_factory=list)
    signal_ids: list[str] = Field(default_factory=list)
    status: str
    assigned_agent_id: str | None = None
    findings_count: int = 0
    duration_ms: int | None = 0


class AuditSastSignalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    tool_name: str
    rule_id: str
    cwe_id: str | None = None
    severity: str
    file_path: str
    line_start: int | None = None
    line_end: int | None = None
    message: str
    snippet: str | None = None
    cluster_key: str | None = None
    triage_status: str
    linked_finding_id: str | None = None


class AuditBlackboardNoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str
    note_type: str
    note_key: str
    payload: dict[str, Any]
    author_agent_id: str | None = None
    created_at: datetime


class AgentEventResponse(BaseModel):
    id: str
    task_id: str
    event_type: str
    type: str | None = None
    agent_id: str | None = None
    agent_role: str | None = None
    phase: str | None = None
    message: str | None = None
    payload: dict[str, Any] | None = None
    tool_name: str | None = None
    tool_input: Any | None = None
    tool_output: Any | None = None
    tool_duration_ms: int | None = None
    finding_id: str | None = None
    tokens_used: int = 0
    metadata: dict[str, Any] | None = None
    sequence: int
    timestamp: datetime


class AgentTreeNodeResponse(BaseModel):
    id: str
    agent_id: str
    agent_name: str
    agent_type: str
    role: str | None = None
    slice_id: str | None = None
    parent_agent_id: str | None = None
    depth: int = 0
    task_description: str | None = None
    knowledge_modules: list[str] | None = None
    status: str = "created"
    result_summary: str | None = None
    findings_count: int = 0
    iterations: int = 0
    tokens_used: int = 0
    tool_calls: int = 0
    duration_ms: int | None = None
    children: list[AgentTreeNodeResponse] = Field(default_factory=list)


class AgentTreeResponse(BaseModel):
    task_id: str
    root_agent_id: str | None = None
    total_agents: int = 0
    running_agents: int = 0
    completed_agents: int = 0
    failed_agents: int = 0
    total_findings: int = 0
    nodes: list[AgentTreeNodeResponse] = Field(default_factory=list)


class CheckpointResponse(BaseModel):
    id: str
    agent_id: str
    agent_name: str
    agent_type: str
    iteration: int = 0
    status: str
    total_tokens: int = 0
    tool_calls: int = 0
    findings_count: int = 0
    checkpoint_type: str = "auto"
    checkpoint_name: str | None = None
    created_at: datetime | None = None


class CheckpointDetailResponse(CheckpointResponse):
    task_id: str
    parent_agent_id: str | None = None
    state_data: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] | None = None


class TaskSummaryResponse(BaseModel):
    task_id: str
    status: str
    progress_percentage: float
    security_score: float
    quality_score: float
    statistics: dict[str, int]
    severity_distribution: dict[str, int]
    vulnerability_types: dict[str, dict[str, int]]
    duration_seconds: float | None = None


# ============ Security & Execution Helpers ============


async def _get_project_root(
    project: Project,
    task_id: str,
    branch_name: str | None = None,
    github_token: str | None = None,
    gitlab_token: str | None = None,
    gitea_token: str | None = None,
    ssh_private_key: str | None = None,
    event_emitter: Any | None = None,
    cancel_check: Callable[[], bool] | None = None,
    with_fingerprint: bool = False,
    workspace_id: str | None = None,
    *,
    bitbucket_token: str | None = None,
    gitblit_token: str | None = None,
) -> str | tuple[str, str]:
    """Resolve and stage a project workspace cleanly (tested directly by security regressions)."""
    del event_emitter
    return await load_project_workspace(
        project,
        task_id,
        branch_name=branch_name,
        github_token=github_token,
        gitlab_token=gitlab_token,
        gitea_token=gitea_token,
        bitbucket_token=bitbucket_token,
        gitblit_token=gitblit_token,
        ssh_private_key=ssh_private_key,
        cancel_check=cancel_check or (lambda: is_task_cancelled(task_id)),
        git_clone_fn=run_git_clone,
        with_fingerprint=with_fingerprint,
        workspace_id=workspace_id,
    )


async def _run_agent_task(
    task_id: str,
    timeout_seconds: float | None,
    *,
    resume: bool = False,
    checkpoint_id: str | None = None,
) -> None:
    """Thin hook for task execution (patchable by unit/reliability tests)."""
    del timeout_seconds
    run_id = _scheduled_run_id.get() or str(uuid4())
    loader = partial(_get_project_root, workspace_id=run_id, with_fingerprint=True)
    await run_v2_task_worker(
        task_id,
        async_session_factory,
        workspace_loader=loader,
        resume=resume,
        checkpoint_id=checkpoint_id,
        scheduled_run_id=run_id,
    )


async def _execute_agent_task(
    task_id: str, *, resume: bool = False, checkpoint_id: str | None = None
) -> None:
    """Supervise background v2 task execution with hard timeout and guaranteed task registry cleanup."""
    async with async_session_factory() as db:
        task = await db.get(AgentTask, task_id)
        if task is None or task.status in _TERMINAL_TASK_STATUSES:
            return
        timeout_seconds = task_timeout_seconds(task)

    options = {"resume": True, "checkpoint_id": checkpoint_id} if resume else {}
    run_id = str(uuid4())
    token = _scheduled_run_id.set(run_id)
    try:
        worker = asyncio.create_task(_run_agent_task(task_id, timeout_seconds, **options))
    finally:
        _scheduled_run_id.reset(token)
    try:
        done, _ = await asyncio.wait((worker,), timeout=timeout_seconds)
        if done:
            worker.result()
            return
        async with async_session_factory() as db:
            task = await locked_run_task(db, task_id, run_id)
            if task is not None:
                task.status = AgentTaskStatus.FAILED
                task.error_message = f"任务执行超过 {int(timeout_seconds)} 秒上限"
                task.completed_at = datetime.now(UTC)
                await db.commit()
    except asyncio.CancelledError:
        pass
    finally:
        if not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


async def _get_authorized_task(
    db: AsyncSession,
    task_id: str,
    current_user: User,
    *,
    permission: ProjectPermission = ProjectPermission.VIEW,
    allow_creator_member: bool = False,
    for_update: bool = False,
) -> tuple[AgentTask, Project]:
    task = await db.get(AgentTask, task_id, with_for_update=for_update)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if allow_creator_member:
        project, _ = await require_task_mutation_permission(
            db, task.project_id, task.created_by, current_user, detail="无权操作此任务"
        )
    else:
        project, _ = await require_project_permission(
            db, task.project_id, current_user, permission, detail="无权访问此任务"
        )
    return task, project


def _serialize_finding(finding: AgentFinding) -> AgentFindingResponse:
    raw_steps = finding.poc_steps
    if isinstance(raw_steps, str):
        try:
            raw_steps = json.loads(raw_steps)
        except Exception:
            raw_steps = [raw_steps]
    steps = [str(s) for s in raw_steps] if isinstance(raw_steps, list) else None

    raw_chain = finding.evidence_chain
    if isinstance(raw_chain, str):
        try:
            raw_chain = json.loads(raw_chain)
        except Exception:
            raw_chain = None

    raw_counter = finding.counter_evidence
    if isinstance(raw_counter, str):
        try:
            raw_counter = json.loads(raw_counter)
        except Exception:
            raw_counter = None

    return AgentFindingResponse(
        id=finding.id,
        candidate_id=finding.finding_metadata.get("candidate_id")
        if isinstance(finding.finding_metadata, dict)
        else None,
        task_id=finding.task_id,
        vulnerability_type=finding.vulnerability_type,
        severity=finding.severity,
        title=finding.title,
        description=finding.description,
        file_path=finding.file_path,
        line_start=finding.line_start,
        line_end=finding.line_end,
        code_snippet=finding.code_snippet,
        status=finding.status or FindingStatus.NEW,
        is_verified=bool(finding.is_verified),
        has_poc=bool(finding.has_poc),
        poc_code=finding.poc_code,
        suggestion=finding.suggestion,
        fix_code=finding.fix_code,
        ai_explanation=finding.ai_explanation,
        ai_confidence=finding.ai_confidence,
        cwe_id=finding.cwe_id,
        original_severity=finding.original_severity,
        evidence_chain=raw_chain if isinstance(raw_chain, list) else None,
        hard_gate_passed=finding.hard_gate_passed,
        critic_verdict=finding.critic_verdict,
        critic_confidence=finding.critic_confidence,
        critic_reasoning=finding.critic_reasoning,
        counter_evidence=raw_counter if isinstance(raw_counter, list) else None,
        attack_preconditions=finding.attack_preconditions,
        verification_tier=finding.verification_tier or VerificationTier.UNVERIFIED,
        poc_output=finding.poc_output,
        poc_steps=steps,
        slice_id=finding.slice_id,
        signal_id=finding.signal_id,
        fix_description=finding.fix_description or finding.suggestion,
        created_at=finding.created_at or datetime.now(UTC),
    )


def _serialize_event(ev: AgentEvent) -> AgentEventResponse:
    meta = ev.event_metadata if isinstance(ev.event_metadata, dict) else {}
    return AgentEventResponse(
        id=ev.id,
        task_id=ev.task_id,
        event_type=ev.event_type,
        type=ev.event_type,
        agent_id=ev.agent_id,
        agent_role=meta.get("agent_role"),
        phase=ev.phase,
        message=ev.message,
        payload=ev.payload if isinstance(ev.payload, dict) else None,
        tool_name=ev.tool_name,
        tool_input=ev.tool_input,
        tool_output=ev.tool_output,
        tool_duration_ms=ev.tool_duration_ms,
        finding_id=ev.finding_id,
        tokens_used=ev.tokens_used or 0,
        metadata=meta or None,
        sequence=ev.sequence or 0,
        timestamp=ev.created_at or datetime.now(UTC),
    )


def _build_tree_response(task_id: str, rows: list[AgentTreeNode]) -> AgentTreeResponse:
    node_map: dict[str, AgentTreeNodeResponse] = {}
    for r in rows:
        node_map[r.agent_id] = AgentTreeNodeResponse(
            id=r.id,
            agent_id=r.agent_id,
            agent_name=r.agent_name,
            agent_type=r.agent_type,
            role=r.role or r.agent_type,
            slice_id=r.slice_id,
            parent_agent_id=r.parent_agent_id,
            depth=r.depth or 0,
            task_description=r.task_description,
            knowledge_modules=r.knowledge_modules
            if isinstance(r.knowledge_modules, list)
            else None,
            status=r.status or "created",
            result_summary=r.result_summary,
            findings_count=r.findings_count or 0,
            iterations=r.iterations or 0,
            tokens_used=r.tokens_used or 0,
            tool_calls=r.tool_calls or 0,
            duration_ms=r.duration_ms,
            children=[],
        )

    roots: list[AgentTreeNodeResponse] = []
    for node in node_map.values():
        parent = node_map.get(node.parent_agent_id) if node.parent_agent_id else None
        if parent is not None and parent.agent_id != node.agent_id:
            parent.children.append(node)
        else:
            roots.append(node)

    return AgentTreeResponse(
        task_id=task_id,
        root_agent_id=roots[0].agent_id if roots else None,
        total_agents=len(node_map),
        running_agents=sum(1 for n in node_map.values() if n.status == "running"),
        completed_agents=sum(1 for n in node_map.values() if n.status == "completed"),
        failed_agents=sum(1 for n in node_map.values() if n.status in {"failed", "error"}),
        total_findings=sum(n.findings_count for n in node_map.values()),
        nodes=roots,
    )


# ============ REST Endpoints ============


@router.post("/", response_model=AgentTaskResponse)
async def create_agent_task(
    request: AgentTaskCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    project, _ = await require_project_permission(
        db, request.project_id, current_user, ProjectPermission.SCAN
    )
    if request.branch_name and not validate_branch_name(request.branch_name):
        raise HTTPException(status_code=400, detail="无效的分支名称")

    task = AgentTask(
        id=str(uuid4()),
        project_id=project.id,
        name=request.name or f"{project.name} 白盒审计",
        description=request.description,
        status=AgentTaskStatus.PENDING,
        current_phase=AgentTaskPhase.BASELINE,
        engine_version="v2",
        engine_mode=request.engine_mode,
        audit_profile=request.audit_profile,
        max_concurrency=request.max_concurrency,
        audit_scope=request.audit_scope,
        target_vulnerabilities=request.target_vulnerabilities,
        verification_level=request.verification_level or "sandbox",
        branch_name=request.branch_name,
        exclude_patterns=request.exclude_patterns,
        target_files=request.target_files,
        max_iterations=request.max_iterations,
        # Explicit SQL NULLs override the legacy ORM insert defaults.
        token_budget=request.token_budget or null(),
        timeout_seconds=request.timeout_seconds or null(),
        security_score=None,
        audit_plan={
            "triggered_by": current_user.id,
            "source_target": project_source_target(project),
        },
        created_by=current_user.id,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)

    background_tasks.add_task(_execute_agent_task, task.id)
    logger.info("Created v2 agent task %s for project %s", task.id, project.name)
    return task


async def _task_responses(db: AsyncSession, tasks: Sequence[AgentTask]) -> list[AgentTaskResponse]:
    responses = [AgentTaskResponse.model_validate(task) for task in tasks]
    missing = {
        r.id: r for r in responses if r.engine_version == "v2" and r.active_duration_ms is None
    }
    if missing:
        durations = await db.execute(
            select(AgentTreeNode.task_id, AgentTreeNode.duration_ms).where(
                AgentTreeNode.task_id.in_(missing), AgentTreeNode.agent_id == "orchestrator"
            )
        )
        for task_id, duration in durations:
            missing[task_id].active_duration_ms = duration
    return responses


@router.get("/", response_model=list[AgentTaskResponse])
async def list_agent_tasks(
    project_id: str | None = None,
    status: str | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
    scope: Annotated[Literal["mine", "all"], Query()] = "all",
) -> Any:
    stmt = (
        select(AgentTask)
        .join(Project, AgentTask.project_id == Project.id)
        .where(accessible_projects_filter(current_user, scope=scope))
    )
    if project_id:
        stmt = stmt.where(AgentTask.project_id == project_id)
    if status:
        stmt = stmt.where(AgentTask.status == status)
    stmt = stmt.order_by(AgentTask.created_at.desc()).offset(skip).limit(limit)
    return await _task_responses(db, (await db.scalars(stmt)).all())


@router.get("/{task_id}", response_model=AgentTaskResponse)
async def get_agent_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    task, _ = await _get_authorized_task(db, task_id, current_user)
    (response,) = await _task_responses(db, [task])
    return response


@router.post("/{task_id}/start")
async def start_agent_task(
    task_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> dict[str, str]:
    task, project = await _get_authorized_task(
        db, task_id, current_user, permission=ProjectPermission.SCAN, for_update=True
    )
    if (task.engine_version or "v1") != "v2":
        raise HTTPException(
            status_code=400, detail="历史 v1 审计任务为只读记录，请新建 v2 审计任务"
        )
    if task_id in _running_asyncio_tasks and not _running_asyncio_tasks[task_id].done():
        return {"message": "任务已在运行中", "task_id": task_id}
    if task.status != AgentTaskStatus.PENDING:
        raise HTTPException(status_code=400, detail=f"当前状态无法启动: {task.status}")
    plan = dict(task.audit_plan) if isinstance(task.audit_plan, dict) else {}
    current_source = project_source_target(project)
    bound_source = plan.get("source_target")
    if isinstance(bound_source, dict) and bound_source != current_source:
        raise HTTPException(
            status_code=409,
            detail="项目源码来源或仓库地址已变更，无法启动旧任务，请新建审计任务",
        )
    task.audit_plan = {
        **plan,
        "triggered_by": current_user.id,
        "source_target": bound_source if isinstance(bound_source, dict) else current_source,
    }
    await db.commit()
    background_tasks.add_task(_execute_agent_task, task_id)
    return {"message": "任务已启动", "task_id": task_id}


@router.post("/{task_id}/resume")
async def resume_agent_task(
    task_id: str,
    background_tasks: BackgroundTasks,
    body: AgentTaskResumeRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> dict[str, Any]:
    task, project = await _get_authorized_task(
        db, task_id, current_user, permission=ProjectPermission.SCAN, for_update=True
    )
    if task.engine_version != "v2":
        raise HTTPException(status_code=400, detail="历史 v1 审计任务为只读记录")
    if task.status == AgentTaskStatus.RUNNING:
        return {"message": "任务已在运行中", "task_id": task_id}
    plan = dict(task.audit_plan) if isinstance(task.audit_plan, dict) else {}
    current_source = project_source_target(project)
    bound_source = plan.get("source_target")
    if isinstance(bound_source, dict) and bound_source != current_source:
        raise HTTPException(
            status_code=409,
            detail="项目源码来源或仓库地址已变更，无法恢复旧任务，请新建审计任务",
        )
    if task.status == AgentTaskStatus.COMPLETED:
        incomplete = await db.scalar(
            select(AuditSlice.id)
            .where(
                AuditSlice.task_id == task_id,
                AuditSlice.status.in_(["pending", "running", "failed"]),
            )
            .limit(1)
        )
        if not (
            incomplete
            or task.error_message
            or plan.get("resumable")
            or (task.slices_completed or 0) < (task.slices_total or 0)
        ):
            raise HTTPException(status_code=400, detail="任务已完整完成，无需断点续跑")
    elif task.status not in {
        AgentTaskStatus.FAILED,
        AgentTaskStatus.CANCELLED,
        AgentTaskStatus.PAUSED,
    }:
        raise HTTPException(status_code=400, detail=f"当前状态无法断点续跑: {task.status}")

    body = body or AgentTaskResumeRequest()
    if body.checkpoint_id is not None:
        exists = await db.scalar(
            select(AgentCheckpoint.id).where(
                AgentCheckpoint.task_id == task_id,
                AgentCheckpoint.id == body.checkpoint_id,
            )
        )
        if not exists:
            raise HTTPException(status_code=404, detail="检查点不存在")
    spent = task.tokens_used or 0
    budget = task.token_budget
    if "token_budget" in body.model_fields_set:
        budget = body.token_budget or None
    elif body.additional_token_budget is not None:
        budget = spent + body.additional_token_budget
    elif task.token_budget and task.status == AgentTaskStatus.COMPLETED:
        # The public status also represents partial and budget-exhausted runs.
        outcome = await db.scalar(
            select(AgentTreeNode.status).where(
                AgentTreeNode.task_id == task_id,
                AgentTreeNode.agent_id == "orchestrator",
            )
        )
        if outcome == "budget_exhausted" or (
            outcome is None and (task.error_message or "").startswith("Token 预算已耗尽")
        ):
            budget = spent + 20_000_000
    queued = {
        **plan,
        **worker_identity(),
        "auto_retry_count": 0,
        "run_id": None,
        "run_started_at": datetime.now(UTC).isoformat(),
        "resume_requested": True,
        "requested_checkpoint_id": body.checkpoint_id,
        "triggered_by": current_user.id,
        "source_target": bound_source if isinstance(bound_source, dict) else current_source,
    }
    result = await db.execute(
        update(AgentTask)
        .where(AgentTask.id == task_id, AgentTask.status == task.status)
        .values(
            status=AgentTaskStatus.RUNNING,
            error_message=None,
            completed_at=None,
            audit_plan=queued,
            token_budget=budget,
            timeout_seconds=(body.timeout_seconds or None)
            if "timeout_seconds" in body.model_fields_set
            else task.timeout_seconds,
        )
    )
    if result.rowcount != 1:
        return {"message": "任务状态已更新", "task_id": task_id}
    await db.commit()
    background_tasks.add_task(
        _execute_agent_task, task_id, resume=True, checkpoint_id=body.checkpoint_id
    )
    return {"message": "已从最近检查点恢复任务", "task_id": task_id, "token_budget": budget}


@router.post("/{task_id}/cancel")
async def cancel_agent_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> dict[str, str]:
    task, _ = await _get_authorized_task(
        db, task_id, current_user, allow_creator_member=True, for_update=True
    )
    local_cancel = _cancel_events.get(task_id)
    result = await db.execute(
        update(AgentTask)
        .where(
            AgentTask.id == task.id,
            AgentTask.status.not_in(_TERMINAL_TASK_STATUSES),
        )
        .values(status=AgentTaskStatus.CANCELLED, completed_at=datetime.now(UTC))
    )
    await db.commit()
    if result.rowcount and local_cancel is not None and _cancel_events.get(task_id) is local_cancel:
        request_task_cancel(task_id)
    return {"message": "任务已取消", "task_id": task_id}


@router.delete("/{task_id}")
async def delete_agent_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> dict[str, str]:
    task, _ = await _get_authorized_task(db, task_id, current_user, allow_creator_member=True)
    request_task_cancel(task_id)
    await db.delete(task)
    await db.commit()
    return {"message": "任务已删除", "task_id": task_id}


@router.get("/{task_id}/findings", response_model=list[AgentFindingResponse])
async def list_agent_findings(
    task_id: str,
    severity: str | None = None,
    vulnerability_type: str | None = None,
    is_verified: bool | None = None,
    include_rejected: bool = False,
    verification_tier: str | None = None,
    critic_verdict: str | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> list[AgentFindingResponse]:
    await _get_authorized_task(db, task_id, current_user)
    stmt = select(AgentFinding).where(AgentFinding.task_id == task_id)
    if not include_rejected and critic_verdict != CriticVerdict.REJECTED_FP:
        stmt = stmt.where(
            (AgentFinding.critic_verdict.is_(None))
            | (AgentFinding.critic_verdict != CriticVerdict.REJECTED_FP)
        )
    if severity:
        stmt = stmt.where(func.lower(AgentFinding.severity) == severity.lower())
    if vulnerability_type:
        stmt = stmt.where(AgentFinding.vulnerability_type == vulnerability_type)
    if is_verified is not None:
        stmt = stmt.where(AgentFinding.is_verified == is_verified)
    if verification_tier:
        stmt = stmt.where(AgentFinding.verification_tier == verification_tier)
    if critic_verdict:
        stmt = stmt.where(AgentFinding.critic_verdict == critic_verdict)

    sev_rank = case(
        (func.lower(AgentFinding.severity) == "critical", 1),
        (func.lower(AgentFinding.severity) == "high", 2),
        (func.lower(AgentFinding.severity) == "medium", 3),
        (func.lower(AgentFinding.severity) == "low", 4),
        else_=5,
    )
    stmt = stmt.order_by(sev_rank, AgentFinding.created_at.desc()).offset(skip).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [_serialize_finding(r) for r in rows]


@router.get("/{task_id}/findings/{finding_id}", response_model=AgentFindingResponse)
async def get_agent_finding(
    task_id: str,
    finding_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> AgentFindingResponse:
    await _get_authorized_task(db, task_id, current_user)
    finding = await db.get(AgentFinding, finding_id)
    if finding is None or finding.task_id != task_id:
        raise HTTPException(status_code=404, detail="发现不存在")
    return _serialize_finding(finding)


@router.patch("/{task_id}/findings/{finding_id}", response_model=AgentFindingResponse)
async def update_agent_finding(
    task_id: str,
    finding_id: str,
    body: FindingUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> AgentFindingResponse:
    task, _ = await _get_authorized_task(
        db, task_id, current_user, permission=ProjectPermission.TRIAGE
    )
    finding = await db.get(AgentFinding, finding_id)
    if finding is None or finding.task_id != task_id:
        raise HTTPException(status_code=404, detail="发现不存在")
    if body.status not in _VALID_FINDING_STATUSES:
        raise HTTPException(status_code=400, detail=f"无效的状态: {body.status}")

    finding.status = body.status
    if body.status in {"confirmed", FindingStatus.VERIFIED}:
        finding.is_verified = True
        if finding.verified_at is None:
            finding.verified_at = datetime.now(UTC)
    elif body.status in {FindingStatus.FALSE_POSITIVE, "rejected_fp"}:
        finding.is_verified = False

    await db.flush()
    all_findings = (
        (await db.execute(select(AgentFinding).where(AgentFinding.task_id == task_id)))
        .scalars()
        .all()
    )
    task.false_positive_count = sum(
        1
        for f in all_findings
        if f.status in {FindingStatus.FALSE_POSITIVE, "rejected_fp"}
        or f.critic_verdict == CriticVerdict.REJECTED_FP
    )
    task.verified_count = sum(
        1 for f in all_findings if f.is_verified and f.critic_verdict != CriticVerdict.REJECTED_FP
    )
    await db.commit()
    await db.refresh(finding)
    return _serialize_finding(finding)


@router.get("/{task_id}/slices", response_model=list[AuditSliceResponse])
async def list_agent_slices(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    await _get_authorized_task(db, task_id, current_user)
    status_rank = case(
        (AuditSlice.status == "running", 1),
        (AuditSlice.status == "completed", 2),
        (AuditSlice.status == "pending", 3),
        (AuditSlice.status == "failed", 4),
        (AuditSlice.status == "skipped_budget", 5),
        else_=6,
    )
    prio_rank = case(
        (AuditSlice.priority == "P0", 1),
        (AuditSlice.priority == "P1", 2),
        (AuditSlice.priority == "P2", 3),
        else_=4,
    )
    rows = (
        (
            await db.execute(
                select(AuditSlice)
                .where(AuditSlice.task_id == task_id)
                .order_by(status_rank, prio_rank, AuditSlice.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return rows


@router.get("/{task_id}/signals", response_model=list[AuditSastSignalResponse])
async def list_agent_signals(
    task_id: str,
    tool_name: str | None = None,
    triage_status: str | None = None,
    severity: str | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    await _get_authorized_task(db, task_id, current_user)
    stmt = select(AuditSastSignal).where(AuditSastSignal.task_id == task_id)
    if tool_name:
        stmt = stmt.where(AuditSastSignal.tool_name == tool_name)
    if triage_status:
        stmt = stmt.where(AuditSastSignal.triage_status == triage_status)
    if severity:
        stmt = stmt.where(func.lower(AuditSastSignal.severity) == severity.lower())
    stmt = stmt.order_by(AuditSastSignal.created_at.asc()).offset(skip).limit(limit)
    return (await db.execute(stmt)).scalars().all()


@router.get("/{task_id}/blackboard", response_model=list[AuditBlackboardNoteResponse])
async def list_agent_blackboard(
    task_id: str,
    note_type: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> Any:
    await _get_authorized_task(db, task_id, current_user)
    stmt = select(AuditBlackboardNote).where(AuditBlackboardNote.task_id == task_id)
    if note_type:
        stmt = stmt.where(AuditBlackboardNote.note_type == note_type)
    stmt = stmt.order_by(AuditBlackboardNote.created_at.asc())
    return (await db.execute(stmt)).scalars().all()


@router.get("/{task_id}/tree", response_model=AgentTreeResponse)
@router.get("/{task_id}/agent-tree", response_model=AgentTreeResponse)
async def get_agent_tree(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> AgentTreeResponse:
    await _get_authorized_task(db, task_id, current_user)
    rows = (
        (
            await db.execute(
                select(AgentTreeNode)
                .where(AgentTreeNode.task_id == task_id)
                .order_by(AgentTreeNode.depth.asc(), AgentTreeNode.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return _build_tree_response(task_id, rows)


@router.get("/{task_id}/events/list", response_model=list[AgentEventResponse])
async def list_agent_events(
    task_id: str,
    response: Response,
    after_sequence: int = Query(0, ge=0),
    before_sequence: int | None = Query(None, ge=1),
    limit: int = Query(500, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> list[AgentEventResponse]:
    await _get_authorized_task(db, task_id, current_user)
    task_events = AgentEvent.task_id == task_id
    total = await db.scalar(select(func.count()).select_from(AgentEvent).where(task_events))
    response.headers["X-Total-Count"] = str(total)
    history = select(AgentEvent).where(task_events)
    if before_sequence is not None and after_sequence == 0:
        page = history.where(AgentEvent.sequence < before_sequence).order_by(
            AgentEvent.sequence.desc(), AgentEvent.id.desc()
        )
        rows = (await db.scalars(page.limit(limit))).all()
        return [_serialize_event(row) for row in reversed(rows)]

    page = history.where(AgentEvent.sequence > after_sequence).order_by(AgentEvent.sequence.asc())
    return [_serialize_event(row) for row in await db.scalars(page.limit(limit))]


@router.get("/{task_id}/events/export")
async def export_agent_events(
    task_id: str,
    format: Literal["json", "markdown"] = Query("json"),
    agent_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> StreamingResponse:
    task, _ = await _get_authorized_task(db, task_id, current_user)
    extension, media_type = (
        ("json", "application/json") if format == "json" else ("md", "text/markdown")
    )
    filename = f"deepaudit-activity-log-{quote(task.id[:8], safe='')}.{extension}"
    return StreamingResponse(
        stream_activity_log(db, task, format, agent_id),
        media_type=f"{media_type}; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


async def _replay_event_history(
    history: Select[tuple[AgentEvent]],
    end_seq: int,
    end_id: str,
) -> AsyncIterator[AgentEvent]:
    # Sequence is not unique for legacy rows. Use the id to break ties across pages.
    event_key = tuple_(AgentEvent.sequence, AgentEvent.id)
    page_query = (
        history.where(event_key <= (end_seq, end_id))
        .order_by(AgentEvent.sequence, AgentEvent.id)
        .limit(_EVENT_REPLAY_BATCH_SIZE)
    )
    query = page_query
    while True:
        async with async_session_factory() as db:
            page = (await db.scalars(query)).all()
        for event in page:
            yield event
        if len(page) < _EVENT_REPLAY_BATCH_SIZE or page[-1].id == end_id:
            return
        last = page[-1]
        query = page_query.where(event_key > (last.sequence, last.id))


@router.get("/{task_id}/events")
@router.get("/{task_id}/stream")
async def stream_agent_events(
    task_id: str,
    after_sequence: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> StreamingResponse:
    # Authentication also uses get_db. Release that same connection before streaming.
    async with db:
        await _get_authorized_task(db, task_id, current_user)

    async def event_generator():
        # Subscribe first so events emitted during the journal read are queued for delivery.
        bus = get_task_bus(task_id)
        queue = bus.subscribe() if bus else None
        try:
            history = select(AgentEvent).where(
                AgentEvent.task_id == task_id, AgentEvent.sequence > after_sequence
            )
            # Read status and the replay boundary in one snapshot. Newer events come from the queue.
            latest = (
                history.with_only_columns(AgentEvent.sequence, AgentEvent.id)
                .order_by(AgentEvent.sequence.desc(), AgentEvent.id.desc())
                .limit(1)
                .subquery()
            )
            async with async_session_factory() as replay:
                snapshot = (
                    await replay.execute(
                        select(AgentTask.status, latest.c.sequence, latest.c.id)
                        .outerjoin_from(AgentTask, latest, true())
                        .where(AgentTask.id == task_id)
                    )
                ).one_or_none()
            if snapshot is None:
                return
            initial_status, end_seq, end_id = snapshot
            last_seq = after_sequence
            if end_seq is not None:
                async for event in _replay_event_history(history, end_seq, end_id):
                    last_seq = event.sequence
                    terminal = event.event_type in _TERMINAL_EVENTS
                    if terminal and (
                        initial_status not in _TERMINAL_TASK_STATUSES or event.id != end_id
                    ):
                        continue
                    data = _serialize_event(event).model_dump_json()
                    yield f"id: {last_seq}\nevent: {event.event_type}\ndata: {data}\n\n"
                    if terminal:
                        return
            if initial_status in _TERMINAL_TASK_STATUSES:
                end_frame = {
                    "id": f"{task_id}-end",
                    "task_id": task_id,
                    "event_type": "task_end",
                    "type": "task_end",
                    "status": initial_status,
                    "sequence": last_seq,
                    "timestamp": datetime.now(UTC).isoformat(),
                }
                yield f"event: task_end\ndata: {json.dumps(end_frame, ensure_ascii=False)}\n\n"
                return
            if queue is None:
                return
            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    hb = {
                        "event_type": "heartbeat",
                        "type": "heartbeat",
                        "task_id": task_id,
                        "timestamp": datetime.now(UTC).isoformat(),
                    }
                    yield f"event: heartbeat\ndata: {json.dumps(hb)}\n\n"
                    if get_task_bus(task_id) is None:
                        return
                    continue

                if ev.sequence and ev.sequence <= last_seq:
                    continue
                frame = runtime_event_to_sse_dict(ev)
                last_seq = max(last_seq, int(frame.get("sequence") or 0))
                yield (
                    f"id: {last_seq}\n"
                    f"event: {frame['event_type']}\n"
                    f"data: {json.dumps(frame, ensure_ascii=False)}\n\n"
                )
                if frame["event_type"] in _TERMINAL_EVENTS:
                    return
        finally:
            if queue is not None:
                bus.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{task_id}/summary", response_model=TaskSummaryResponse)
async def get_agent_task_summary(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> TaskSummaryResponse:
    task, _ = await _get_authorized_task(db, task_id, current_user)
    findings = (
        (await db.execute(select(AgentFinding).where(AgentFinding.task_id == task_id)))
        .scalars()
        .all()
    )
    active = [f for f in findings if f.critic_verdict != CriticVerdict.REJECTED_FP]

    vuln_types: dict[str, dict[str, int]] = {}
    for f in active:
        bucket = vuln_types.setdefault(f.vulnerability_type, {"total": 0, "verified": 0})
        bucket["total"] += 1
        if f.is_verified:
            bucket["verified"] += 1

    duration = (
        (task.completed_at - task.started_at).total_seconds()
        if task.completed_at and task.started_at
        else None
    )
    return TaskSummaryResponse(
        task_id=task.id,
        status=task.status,
        progress_percentage=task.progress_percentage,
        security_score=float(task.security_score or 0.0),
        quality_score=float(task.quality_score or 0.0),
        statistics={
            "total_files": task.total_files or 0,
            "indexed_files": task.indexed_files or 0,
            "analyzed_files": task.analyzed_files or 0,
            "files_with_findings": task.files_with_findings or 0,
            "total_chunks": task.total_chunks or 0,
            "findings_count": len(active),
            "verified_count": sum(1 for f in active if f.is_verified),
            "false_positive_count": task.false_positive_count or 0,
        },
        severity_distribution={
            "critical": sum(1 for f in active if (f.severity or "").lower() == "critical"),
            "high": sum(1 for f in active if (f.severity or "").lower() == "high"),
            "medium": sum(1 for f in active if (f.severity or "").lower() == "medium"),
            "low": sum(1 for f in active if (f.severity or "").lower() == "low"),
        },
        vulnerability_types=vuln_types,
        duration_seconds=duration,
    )


@router.get("/{task_id}/checkpoints", response_model=list[CheckpointResponse])
async def list_agent_checkpoints(
    task_id: str,
    agent_id: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> list[CheckpointResponse]:
    await _get_authorized_task(db, task_id, current_user)
    stmt = (
        select(AgentCheckpoint)
        .options(defer(AgentCheckpoint.state_data), defer(AgentCheckpoint.checkpoint_metadata))
        .where(AgentCheckpoint.task_id == task_id)
    )
    if agent_id:
        stmt = stmt.where(AgentCheckpoint.agent_id == agent_id)
    stmt = stmt.order_by(AgentCheckpoint.created_at.desc(), AgentCheckpoint.id.desc()).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [
        CheckpointResponse(
            id=r.id,
            agent_id=r.agent_id,
            agent_name=r.agent_name,
            agent_type=r.agent_type,
            iteration=r.iteration or 0,
            status=r.status,
            total_tokens=r.total_tokens or 0,
            tool_calls=r.tool_calls or 0,
            findings_count=r.findings_count or 0,
            checkpoint_type=r.checkpoint_type or "auto",
            checkpoint_name=r.checkpoint_name,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/{task_id}/checkpoints/{checkpoint_id}", response_model=CheckpointDetailResponse)
async def get_agent_checkpoint(
    task_id: str,
    checkpoint_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
) -> CheckpointDetailResponse:
    await _get_authorized_task(db, task_id, current_user)
    row = await db.get(AgentCheckpoint, checkpoint_id)
    if row is None or row.task_id != task_id:
        raise HTTPException(status_code=404, detail="检查点不存在")
    try:
        state_data = json.loads(row.state_data) if row.state_data else {}
    except Exception:
        state_data = {"raw": row.state_data}
    return CheckpointDetailResponse(
        id=row.id,
        task_id=row.task_id,
        agent_id=row.agent_id,
        agent_name=row.agent_name,
        agent_type=row.agent_type,
        parent_agent_id=row.parent_agent_id,
        iteration=row.iteration or 0,
        status=row.status,
        total_tokens=row.total_tokens or 0,
        tool_calls=row.tool_calls or 0,
        findings_count=row.findings_count or 0,
        checkpoint_type=row.checkpoint_type or "auto",
        checkpoint_name=row.checkpoint_name,
        created_at=row.created_at,
        state_data=state_data if isinstance(state_data, dict) else {"value": state_data},
        metadata=row.checkpoint_metadata,
    )


@router.get("/{task_id}/report")
@router.get("/{task_id}/export")
async def generate_audit_report(
    task_id: str,
    format: Literal["markdown", "json", "pdf", "sarif"] = Query("markdown"),
    locale: str = "zh",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(deps.get_current_user),
):
    task, project = await _get_authorized_task(db, task_id, current_user)
    sev_rank = case(
        (func.lower(AgentFinding.severity) == "critical", 1),
        (func.lower(AgentFinding.severity) == "high", 2),
        (func.lower(AgentFinding.severity) == "medium", 3),
        (func.lower(AgentFinding.severity) == "low", 4),
        else_=5,
    )
    findings = (
        (
            await db.execute(
                select(AgentFinding)
                .where(AgentFinding.task_id == task_id)
                .order_by(sev_rank, AgentFinding.created_at.desc())
            )
        )
        .scalars()
        .all()
    )

    if format == "json":
        return build_json_report(task, project.name, findings)

    if format == "sarif":
        return Response(
            content=json.dumps(build_sarif_report(task, findings), ensure_ascii=False),
            media_type="application/sarif+json",
            headers={
                "Content-Disposition": f'attachment; filename="audit-report-{task.id[:8]}.sarif"'
            },
        )

    if format == "pdf":
        from app.services.report_generator import ReportGenerator

        active_dicts = [
            _serialize_finding(f).model_dump()
            for f in findings
            if f.critic_verdict != CriticVerdict.REJECTED_FP
        ]
        pdf_bytes = ReportGenerator.generate_agent_report(
            {
                "id": task.id,
                "engine_version": task.engine_version,
                "engine_mode": task.engine_mode,
                "security_score": task.security_score,
                "quality_score": task.quality_score,
                "analyzed_files": task.analyzed_files,
            },
            active_dicts,
            project=project.name,
            locale=locale,
        )
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="audit-report-{task.id[:8]}.pdf"'
            },
        )

    markdown = build_markdown_report(task, project.name, findings, locale=locale)
    return Response(
        content=markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="audit-report-{task.id[:8]}.md"'},
    )


__all__ = [
    "router",
    "_get_project_root",
    "_execute_agent_task",
    "_run_agent_task",
    "_running_asyncio_tasks",
    "run_git_clone",
    "validate_git_url",
    "validate_branch_name",
]
