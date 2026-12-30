"""Task-local runtime registry, DB persistence bridge, and Markdown/JSON report builders for v2 audits."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import and_, delete, func, insert, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

# isort: split
from app.core.encryption import (
    SENSITIVE_LLM_FIELDS,
    SENSITIVE_OTHER_FIELDS,
    decrypt_config,
    decrypt_sensitive_data,
)
from app.core.permissions import ProjectPermission, user_has_project_permission_by_id
from app.models.agent_task import (
    AgentCheckpoint,
    AgentEvent,
    AgentFinding,
    AgentTask,
    AgentTaskStatus,
    AgentTreeNode,
    AuditBlackboardNote,
    AuditSastSignal,
    AuditSlice,
    CriticVerdict,
    FindingStatus,
    VerificationTier,
)
from app.models.project import Project
from app.models.user_config import UserConfig
from app.services.git_ssh_service import GitSSHOperations
from app.services.llm import LLMError, LLMService
from app.services.llm.factory import LLMFactory
from app.services.llm.types import FatalLLMError
from app.services.report_locale import ReportLocale
from app.utils.redaction import redact_log_value
from app.utils.repo_utils import repository_token

from .agents.budget import AuditTokenBudget
from .blackboard import models as board_models
from .blackboard.store import apply_blackboard_delta
from .pipeline import (
    AgentTreeNodeRecord,
    AuditPipelineConfig,
    AuditPipelineResult,
    _compact_agent_checkpoint,
    run_standalone_audit,
)
from .runtime import RuntimeEvent, TaskEventBus
from .runtime.gateway import is_recoverable_error
from .workspace_loader import cleanup_workspace, load_project_workspace, workspace_fingerprint

logger = logging.getLogger(__name__)

# Task-local runtime registries (per-process active tasks)
_running_asyncio_tasks: dict[str, asyncio.Task] = {}
_task_buses: dict[str, TaskEventBus] = {}
_cancel_events: dict[str, asyncio.Event] = {}
_process_nonce = uuid4().int >> 65
_PRESENCE_LOCK = -0x444155444954


def worker_instance_id() -> int:
    return _process_nonce ^ os.getpid()


def worker_identity() -> dict[str, int]:
    return {"worker_instance": worker_instance_id(), "worker_pid": os.getpid()}


@asynccontextmanager
async def worker_presence(db):
    """A session lock lets startup distinguish live PostgreSQL workers from crashed ones."""
    if db.get_bind().dialect.name != "postgresql":
        yield True
        return
    key = worker_instance_id()
    async with db.bind.connect() as connection:
        await connection.scalar(select(func.pg_advisory_lock(key)))
        first = await connection.scalar(select(func.pg_try_advisory_lock(_PRESENCE_LOCK)))
        await connection.scalar(select(func.pg_advisory_lock_shared(_PRESENCE_LOCK)))
        if first:
            await connection.scalar(select(func.pg_advisory_unlock(_PRESENCE_LOCK)))
        await connection.commit()
        try:
            yield first
        finally:
            await connection.scalar(select(func.pg_advisory_unlock(key)))
            await connection.scalar(select(func.pg_advisory_unlock_shared(_PRESENCE_LOCK)))
            await connection.commit()


_LIVE_ONLY_EVENTS = {"thinking_delta", "reasoning_delta"}
_LIVE_CHECKPOINT_TYPES = ("start", "turn", "tool_result", "write_intent")
_TERMINAL_EVENTS = {"task_complete", "task_cancel", "task_error", "task_end"}

_STATUS_MAP = {
    "running": AgentTaskStatus.RUNNING,
    "completed": AgentTaskStatus.COMPLETED,
    "partial": AgentTaskStatus.COMPLETED,
    "budget_exhausted": AgentTaskStatus.COMPLETED,
    "cancelled": AgentTaskStatus.CANCELLED,
    "timed_out": AgentTaskStatus.FAILED,
    "failed": AgentTaskStatus.FAILED,
}


def is_task_cancelled(task_id: str) -> bool:
    ev = _cancel_events.get(task_id)
    return bool(ev and ev.is_set())


def get_task_bus(task_id: str) -> TaskEventBus | None:
    return _task_buses.get(task_id)


def task_timeout_seconds(task: AgentTask) -> float | None:
    timeout = task.timeout_seconds
    return timeout if timeout is not None and timeout > 0 else None


def request_task_cancel(task_id: str) -> bool:
    ev = _cancel_events.get(task_id)
    if ev is not None:
        ev.set()
    running = _running_asyncio_tasks.get(task_id)
    if running and not running.done():
        running.cancel()
        return True
    return ev is not None


def _run_match(task_id, run_id, statuses):
    return (
        AgentTask.id == task_id,
        AgentTask.audit_plan["run_id"].as_string() == run_id,
        AgentTask.status.in_(statuses),
    )


async def _lock_task_row(db, task_id, match):
    if db.get_bind().dialect.name == "sqlite":
        # SQLite ignores FOR UPDATE. Acquire the writer lock before reading the row.
        lock = (
            update(AgentTask)
            .where(*match)
            .values(updated_at=AgentTask.updated_at)
            .returning(AgentTask.id)
        )
    else:
        lock = select(AgentTask.id).where(*match).with_for_update()
    if await db.scalar(lock) is None:
        return None
    return await db.get(AgentTask, task_id, populate_existing=True)


async def locked_run_task(db, task_id, run_id, statuses=(AgentTaskStatus.RUNNING,)):
    """Fence writes in the same transaction as the ownership check."""
    return await _lock_task_row(db, task_id, _run_match(task_id, run_id, statuses))


class _InactiveRun(asyncio.CancelledError):
    """The database rejected this worker's write after cancellation or a new claim."""


async def _checkpoint_task(db, task_id, run_id, status):
    if run_id is None:
        task = await _lock_task_row(db, task_id, (AgentTask.id == task_id,))
        if task and (task.audit_plan or {}).get("run_id"):
            raise _InactiveRun
        if task and task.status == AgentTaskStatus.CANCELLED and status != "cancelled":
            raise _InactiveRun
        return task
    allowed = (
        (AgentTaskStatus.RUNNING, status)
        if status in {"cancelled", "failed"}
        else (AgentTaskStatus.RUNNING,)
    )
    task = await locked_run_task(db, task_id, run_id, allowed)
    if task is None:
        raise _InactiveRun
    return task


def runtime_event_to_sse_dict(event: RuntimeEvent) -> dict[str, Any]:
    """Serialize a live RuntimeEvent into the exact JSON frame expected by frontend useAgentAuditState."""
    payload = dict(event.payload or {})
    artifact = payload.get("artifact") if isinstance(payload.get("artifact"), dict) else {}
    event_type = event.event_type
    message = event.message
    if event_type == "progress" and event.message in {
        "baseline",
        "architect",
        "hunting",
        "critic",
        "verification",
        "reporting",
    }:
        sse_type = "phase_start"
    elif event_type == "artifact_submitted":
        art = payload.get("artifact_type") or artifact.get("artifact_type") or ""
        if art == "candidate_finding":
            sse_type = "finding_new"
            message = payload.get("title") or artifact.get("title") or message
        elif art == "slice_complete":
            sse_type = "slice_complete"
            message = artifact.get("summary") or message
        elif art == "critic_review":
            verdict = payload.get("verdict") or artifact.get("verdict") or ""
            sse_type = "finding_rejected_fp" if verdict == "rejected_fp" else "finding_update"
            fid = payload.get("finding_id") or artifact.get("finding_id") or ""
            message = f"{verdict.upper()} · {fid}" if verdict else message
        elif art == "verification_record":
            sse_type = "finding_verified"
            tier = payload.get("verification_tier") or artifact.get("verification_tier") or ""
            status = payload.get("verification_status") or artifact.get("verification_status") or ""
            fid = payload.get("finding_id") or artifact.get("finding_id") or ""
            message = f"{status.upper()} ({tier}) · {fid}" if (status or tier) else message
        else:
            sse_type = event_type
    else:
        sse_type = event_type

    finding_id = payload.get("finding_id") or artifact.get("finding_id")
    return {
        "id": f"{event.task_id}-{event.sequence}",
        "task_id": event.task_id,
        "event_type": sse_type,
        "type": sse_type,
        "agent_id": event.agent_id,
        "agent_role": event.agent_role,
        "phase": event.phase,
        "message": message,
        "payload": payload,
        "tool_name": payload.get("tool_name") or payload.get("name"),
        "tool_input": payload.get("arguments") or payload.get("input"),
        "tool_output": payload.get("output") or payload.get("preview"),
        "tool_duration_ms": payload.get("duration_ms"),
        "finding_id": finding_id,
        "tokens_used": payload.get("tokens_used") or 0,
        "metadata": payload,
        "sequence": event.sequence,
        "timestamp": event.timestamp.isoformat()
        if event.timestamp
        else datetime.now(UTC).isoformat(),
    }


def _clean_pg_value(value: Any) -> Any:
    """Recursively strip NUL bytes which PostgreSQL TEXT/JSON reject."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {str(k).replace("\x00", ""): _clean_pg_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_pg_value(v) for v in value]
    if isinstance(value, tuple):
        return [_clean_pg_value(v) for v in value]
    return value


def _clamp(value: str | None, limit: int) -> str | None:
    if value is None:
        return None
    cleaned = str(value).replace("\x00", "")
    return cleaned[:limit] if len(cleaned) > limit else cleaned


async def _add_checkpoint(db, task: AgentTask, record: dict) -> None:
    # Both callers hold the task row lock through the journal and node updates.
    agent_id = _clamp(record["agent_id"], 50)
    kind = _clamp(record.get("checkpoint_type", "auto"), 30)
    live_scope = (
        AgentCheckpoint.task_id == task.id,
        AgentCheckpoint.agent_id == agent_id,
        AgentCheckpoint.checkpoint_type.in_(_LIVE_CHECKPOINT_TYPES),
    )
    live_id = None
    state = record["state_data"]
    plan = task.audit_plan or {}
    metadata = record.get("metadata")
    revision = plan.get("source_revision")
    revision_scope = (
        (AgentCheckpoint.checkpoint_metadata["source_revision"].as_string() == revision,)
        if revision
        else ()
    )
    live_scope += revision_scope
    if revision:
        metadata = {**(metadata or {}), "source_revision": revision}
    if agent_id == "orchestrator" and "blackboard" in state and plan.get("source_fingerprint"):
        state = {
            **state,
            "source_fingerprint": plan["source_fingerprint"],
            "source_revision": revision,
        }
    if agent_id != "orchestrator":
        if kind in _LIVE_CHECKPOINT_TYPES:
            live_id = await db.scalar(
                select(AgentCheckpoint.id)
                .where(*live_scope)
                .order_by(AgentCheckpoint.created_at.desc(), AgentCheckpoint.id.desc())
                .limit(1)
            )
        elif kind == "completed":
            state = _compact_agent_checkpoint(state)
            await db.execute(delete(AgentCheckpoint).where(*live_scope))
    elif kind == "review":
        review_name = _clamp(record.get("checkpoint_name"), 255)
        live_id = await db.scalar(
            select(AgentCheckpoint.id)
            .where(
                AgentCheckpoint.task_id == task.id,
                AgentCheckpoint.agent_id == "orchestrator",
                AgentCheckpoint.checkpoint_type == "review",
                AgentCheckpoint.checkpoint_name == review_name,
                *revision_scope,
            )
            .order_by(AgentCheckpoint.created_at.desc(), AgentCheckpoint.id.desc())
            .limit(1)
        )
    values = {
        "iteration": record.get("iteration", 0),
        "status": _clamp(record["status"], 30),
        "total_tokens": record.get("total_tokens", 0),
        "tool_calls": record.get("tool_calls", 0),
        "findings_count": record.get("findings_count", 0),
        "checkpoint_type": kind,
        "checkpoint_name": _clamp(record.get("checkpoint_name"), 255),
        "state_data": json.dumps(_clean_pg_value(state), ensure_ascii=False, allow_nan=False),
        "checkpoint_metadata": _clean_pg_value(metadata),
        "created_at": datetime.now(UTC),
    }
    if live_id is not None:
        await db.execute(
            update(AgentCheckpoint).where(AgentCheckpoint.id == live_id).values(**values)
        )
    else:
        db.add(
            AgentCheckpoint(
                task_id=task.id,
                agent_id=agent_id,
                agent_name=_clamp(record["agent_name"], 255),
                agent_type=_clamp(record["agent_type"], 50),
                parent_agent_id=_clamp(record.get("parent_agent_id"), 50),
                **values,
            )
        )
    count = plan.get("checkpoint_count")
    if count is None or (agent_id != "orchestrator" and kind == "completed"):
        await db.flush()
        count = await db.scalar(
            select(func.count())
            .select_from(AgentCheckpoint)
            .where(AgentCheckpoint.task_id == task.id)
        )
    elif live_id is None:
        count += 1
    task.audit_plan = {
        **plan,
        "auto_retry_count": plan.get("auto_retry_count", 0),
        "checkpoint_count": count,
        "resumable": record["agent_id"] != "orchestrator" or record["status"] != "completed",
    }


def _write_slice(db, task_id, s: board_models.AuditSlice, row):
    slice_key = _clamp(s.slice_id, 255) or s.slice_id[:255]
    if row is None:
        row = AuditSlice(
            id=str(uuid4()),
            task_id=task_id,
            slice_key=slice_key,
            slice_type=_clamp(s.slice_type, 32) or "module",
            title=_clamp(s.title, 500) or slice_key,
        )
        db.add(row)
    row.slice_type = _clamp(s.slice_type, 32) or "module"
    row.title = _clamp(s.title, 500) or slice_key
    row.priority = _clamp(s.priority, 2) or "P1"
    row.target_files = _clean_pg_value(list(s.target_files))
    row.entry_points = _clean_pg_value(list(s.entry_points))
    row.signal_ids = _clean_pg_value(list(s.signal_ids))
    row.status = _clamp(s.status, 32) or "pending"
    row.assigned_agent_id = _clamp(s.assigned_agent_id, 64)
    row.findings_count = int(s.findings_count or 0)
    row.duration_ms = int(s.duration_ms or 0)
    if s.status == "completed" and row.completed_at is None:
        row.completed_at = datetime.now(UTC)
    return row


def _write_node(db, task_id, node: AgentTreeNodeRecord, row, slice_id):
    if row is None:
        row = AgentTreeNode(task_id=task_id, agent_id=_clamp(node.agent_id, 50))
        db.add(row)
    row.agent_name = _clamp(node.name, 255)
    row.agent_type = row.role = _clamp(node.role, 50)
    row.parent_agent_id = _clamp(node.parent_agent_id, 50)
    row.depth, row.slice_id = node.depth, slice_id
    row.status = _clamp(node.status, 30)
    row.result_summary = _clean_pg_value(node.result_summary)
    row.findings_count, row.iterations = node.findings_count, node.iterations
    row.tool_calls, row.tokens_used, row.duration_ms = (
        node.tool_calls,
        node.tokens_used,
        node.duration_ms,
    )
    state = node.checkpoint_state
    if node.status == "completed" and node.agent_id != "orchestrator":
        state = _compact_agent_checkpoint(state)
    row.checkpoint_state = _clean_pg_value(state)


def _checkpoint_node(record: dict) -> AgentTreeNodeRecord:
    state = record["state_data"]
    meta = record.get("metadata") or {}
    run_state = state.get("state", {})
    return AgentTreeNodeRecord(
        agent_id=record["agent_id"],
        name=record["agent_name"],
        role=record["agent_type"],
        parent_agent_id=record.get("parent_agent_id"),
        slice_id=state.get("slice_id") or meta.get("slice_id"),
        depth=meta.get("depth", 1),
        status=record["status"],
        iterations=record.get("iteration", 0),
        tool_calls=record.get("tool_calls", 0),
        tokens_used=record.get("total_tokens", 0),
        findings_count=record.get("findings_count", 0),
        duration_ms=meta.get("duration_ms", run_state.get("duration_ms", 0)),
        result_summary=meta.get("result_summary")
        or run_state.get("error")
        or run_state.get("final_text", ""),
        checkpoint_state=state,
    )


async def persist_checkpoint(
    session_factory, task_id: str, record: dict, *, snapshot=None, run_id=None
) -> None:
    """Commit the journal and its materialized state together."""
    if snapshot is not None:
        await sync_pipeline_state(
            session_factory, task_id, snapshot, checkpoint=record, run_id=run_id
        )
        return
    async with session_factory() as db:
        task = await _checkpoint_task(db, task_id, run_id, record["status"])
        if task is None:
            return
        await _add_checkpoint(db, task, record)
        if record.get("checkpoint_type") == "slice_state":
            elapsed = record["metadata"]["active_duration_ms"]
            task.audit_plan = {
                **task.audit_plan,
                "active_duration_ms": max(elapsed, task.audit_plan.get("active_duration_ms", 0)),
                "run_started_at": datetime.now(UTC).isoformat(),
            }
            for value in record["metadata"]["blackboard_delta"]["slices"].values():
                item = board_models.AuditSlice.model_validate(value)
                row = await db.scalar(
                    select(AuditSlice).where(
                        AuditSlice.task_id == task_id,
                        AuditSlice.slice_key == _clamp(item.slice_id, 255),
                    )
                )
                was_completed = bool(row and row.status == "completed")
                if row is None:
                    task.slices_total += 1
                _write_slice(db, task_id, item, row)
                task.slices_completed += int(item.status == "completed") - int(was_completed)
        elif record["agent_id"] != "orchestrator":
            node = _checkpoint_node(record)
            row = await db.scalar(
                select(AgentTreeNode).where(
                    AgentTreeNode.task_id == task_id,
                    AgentTreeNode.agent_id == _clamp(node.agent_id, 50),
                )
            )
            slice_row = (
                await db.scalar(
                    select(AuditSlice).where(
                        AuditSlice.task_id == task_id, AuditSlice.slice_key == node.slice_id
                    )
                )
                if node.slice_id
                else None
            )
            if slice_row and node.status == "running" and slice_row.status != "completed":
                slice_row.status, slice_row.assigned_agent_id = "running", node.agent_id
            _write_node(db, task_id, node, row, slice_row.id if slice_row else None)
            if usage := record.get("task_usage"):
                task.tokens_used, task.tokens_prompt = usage["total_tokens"], usage["prompt_tokens"]
                task.tokens_completion, task.tokens_cached = (
                    usage["completion_tokens"],
                    usage["cached_tokens"],
                )
        await db.commit()


async def persist_runtime_event(
    session_factory: Callable, event: RuntimeEvent, *, run_id=None
) -> None:
    """Persist durable runtime events to agent_events (skipping high-volume token deltas)."""
    if event.event_type in _LIVE_ONLY_EVENTS:
        return
    frame = runtime_event_to_sse_dict(event)
    try:
        async with session_factory() as db:
            values = {
                "id": str(uuid4()),
                "task_id": event.task_id,
                "event_type": _clamp(frame["event_type"], 50) or "info",
                "phase": _clamp(frame["phase"], 50),
                "message": _clean_pg_value(frame["message"]),
                "agent_id": _clamp(frame["agent_id"], 64),
                "payload": _clean_pg_value(frame["payload"]),
                "tool_name": _clamp(frame["tool_name"], 100),
                "tool_input": _clean_pg_value(frame["tool_input"]),
                "tool_output": _clean_pg_value(frame["tool_output"]),
                "tool_duration_ms": frame["tool_duration_ms"],
                "finding_id": _clamp(frame["finding_id"], 36),
                "tokens_used": int(frame["tokens_used"] or 0),
                "event_metadata": _clean_pg_value(
                    {"agent_role": event.agent_role, **(frame["payload"] or {})}
                ),
                "sequence": event.sequence,
            }
            if run_id is None:
                db.add(AgentEvent(**values))
            else:
                # Serialize the append against a new claim or cancellation in a single
                # statement. The final event follows its matching terminal snapshot.
                outcome = (event.payload or {}).get("status")
                terminal = event.event_type in ("task_complete", "error") and outcome in _STATUS_MAP
                statuses = (
                    (AgentTaskStatus.RUNNING, _STATUS_MAP[outcome])
                    if terminal
                    else (AgentTaskStatus.RUNNING,)
                )
                table = AgentEvent.__table__
                columns = [literal(value, type_=table.c[key].type) for key, value in values.items()]
                owned = (
                    select(*columns)
                    .select_from(AgentTask)
                    .where(*_run_match(event.task_id, run_id, statuses))
                    .with_for_update(read=True)
                )
                written = await db.scalar(
                    insert(table).from_select(list(values), owned).returning(table.c.id)
                )
                if written is None and not terminal:
                    raise _InactiveRun
            await db.commit()
    except Exception:
        logger.exception(
            "Failed to persist runtime event %s for task %s", event.event_type, event.task_id
        )


async def _sync_notes(db, task_id, notes, delta):
    """Reconcile just the touched keys. Custom rules are a list and may share a name."""
    values = []
    filters = []
    for field, kind, fallback in (
        ("defense_primitives", "defense", "defense"),
        ("function_summaries", "function_summary", "fn"),
    ):
        records = notes.get(field) or (notes.get("defenses") if kind == "defense" else {}) or {}
        keys = records if delta is None else delta.get(field, {})
        if not keys:
            continue
        changed_keys = (
            {_clamp(str(key), 500) or fallback for key in keys} if delta is not None else None
        )
        for key, payload in records.items():
            note_key = _clamp(str(key), 500) or fallback
            if changed_keys is not None and note_key not in changed_keys:
                continue
            author = payload.get("author_agent_id") if isinstance(payload, dict) else None
            values.append((kind, note_key, payload, author))
        if changed_keys is not None:
            filters.append(
                (AuditBlackboardNote.note_type == kind)
                & AuditBlackboardNote.note_key.in_(changed_keys)
            )

    if delta is None or "taint_spec" in delta:
        filters.append(AuditBlackboardNote.note_type == "taint_spec")
        spec = notes.get("taint_spec") or {}
        if any(spec.get(k) for k in ("sources", "sinks", "sanitizers", "notes")):
            values.append(("taint_spec", "project_taint_spec", spec, None))
    if delta is None or "custom_rules" in delta:
        filters.append(AuditBlackboardNote.note_type == "custom_rule")
        for idx, note in enumerate(notes.get("custom_rules") or []):
            payload = note.get("payload", note) if isinstance(note, dict) else {"value": note}
            key = _clamp(str(payload.get("rule_name") or f"rule-{idx}"), 500)
            values.append(
                (
                    "custom_rule",
                    key,
                    payload,
                    note.get("author_agent_id") if isinstance(note, dict) else None,
                )
            )

    query = select(AuditBlackboardNote).where(AuditBlackboardNote.task_id == task_id)
    if delta is not None:
        if not filters:
            return
        query = query.where(or_(*filters))
    existing = defaultdict(deque)
    for row in await db.scalars(
        query.order_by(AuditBlackboardNote.created_at, AuditBlackboardNote.id)
    ):
        existing[row.note_type, row.note_key].append(row)
    for kind, key, payload, author in values:
        rows = existing[kind, key]
        if rows:
            row = rows.popleft()
        else:
            row = AuditBlackboardNote(
                task_id=task_id, note_type=kind, note_key=key, created_at=datetime.now(UTC)
            )
            db.add(row)
        row.payload = _clean_pg_value(payload)
        row.author_agent_id = _clamp(author, 64)
    for rows in existing.values():
        for obsolete in rows:
            await db.delete(obsolete)


async def sync_pipeline_state(
    session_factory: Callable,
    task_id: str,
    snapshot: AuditPipelineResult,
    *,
    checkpoint: dict | None = None,
    run_id: str | None = None,
) -> None:
    """Synchronize an AuditPipelineResult phase snapshot into PostgreSQL tables."""
    sampled_at = datetime.now(UTC)
    async with session_factory() as db:
        task = await _checkpoint_task(db, task_id, run_id, snapshot.status)
        if task is None:
            return

        # 1. Upsert slices and maintain slice_key -> DB UUID map
        existing_slices = {
            row.slice_key: row
            for row in (await db.execute(select(AuditSlice).where(AuditSlice.task_id == task_id)))
            .scalars()
            .all()
        }
        slice_id_map: dict[str, str] = {}
        for s in snapshot.slices:
            key = _clamp(s.slice_id, 255)
            row = _write_slice(db, task_id, s, existing_slices.get(key))
            existing_slices[key] = row
            slice_id_map[s.slice_id] = row.id
        # The planner can merge provisional Architect slices after their first durable write.
        current_slice_ids = set(slice_id_map.values())
        obsolete = [
            row.id
            for row in existing_slices.values()
            if row.status == "pending" and row.id not in current_slice_ids
        ]
        if obsolete:
            await db.execute(delete(AuditSlice).where(AuditSlice.id.in_(obsolete)))

        # 2. Upsert SAST signals and maintain signal_id -> DB UUID map
        existing_signals = {
            (row.raw_metadata or {}).get("signal_id", row.id): row
            for row in (
                await db.execute(select(AuditSastSignal).where(AuditSastSignal.task_id == task_id))
            )
            .scalars()
            .all()
        }
        signal_id_map: dict[str, str] = {}
        for sig in snapshot.signals:
            row = existing_signals.get(sig.signal_id)
            if row is None:
                row = AuditSastSignal(
                    id=str(uuid4()),
                    task_id=task_id,
                    tool_name=_clamp(sig.tool_name, 100) or "sast",
                    rule_id=_clamp(sig.rule_id, 255) or "unknown",
                    severity=_clamp(sig.severity, 20) or "medium",
                    file_path=_clamp(sig.file_path, 500) or "",
                    message=_clean_pg_value(sig.message) or "",
                )
                db.add(row)
                existing_signals[sig.signal_id] = row
            row.cwe_id = _clamp(sig.cwe_id, 32)
            row.severity = _clamp(sig.severity, 20) or "medium"
            row.line_start = sig.line_start
            row.line_end = sig.line_end
            row.message = _clean_pg_value(sig.message) or ""
            row.snippet = _clean_pg_value(sig.snippet)
            row.cluster_key = _clamp(sig.cluster_key, 500)
            row.triage_status = _clamp(sig.triage_status, 32) or "pending"
            row.raw_metadata = _clean_pg_value(
                {"signal_id": sig.signal_id, "linked_candidate_id": sig.linked_finding_id}
            )
            signal_id_map[sig.signal_id] = row.id

        await db.flush()

        # 3. Upsert findings (preserving accepted, downgraded, unreviewed, and rejected_fp)
        existing_findings = {
            (row.finding_metadata or {}).get("candidate_id", row.id): row
            for row in (
                await db.execute(select(AgentFinding).where(AgentFinding.task_id == task_id))
            )
            .scalars()
            .all()
        }
        finding_id_map: dict[str, str] = {}
        for cand in snapshot.findings:
            row = existing_findings.get(cand.finding_id)
            if row is None:
                row = AgentFinding(
                    id=str(uuid4()),
                    task_id=task_id,
                    vulnerability_type=_clamp(cand.vulnerability_type, 100) or "other",
                    severity=_clamp(cand.severity.lower(), 20) or "medium",
                    title=_clamp(cand.title, 500) or "Untitled finding",
                )
                db.add(row)
                existing_findings[cand.finding_id] = row

            chain_dicts = _clean_pg_value([step.model_dump() for step in cand.evidence_chain])
            primary_snippet = chain_dicts[-1].get("code_snippet") if chain_dicts else None
            preconditions = (
                "\n".join(cand.attack_preconditions)
                if isinstance(cand.attack_preconditions, list)
                else cand.attack_preconditions
            )
            is_verified = cand.verification_status == "confirmed"
            if cand.critic_verdict == CriticVerdict.REJECTED_FP:
                status = FindingStatus.FALSE_POSITIVE
            elif is_verified:
                status = FindingStatus.VERIFIED
            else:
                status = (
                    row.status
                    if row.status in {FindingStatus.FIXED, FindingStatus.WONT_FIX}
                    else FindingStatus.NEW
                )

            row.vulnerability_type = _clamp(cand.vulnerability_type, 100) or "other"
            row.severity = _clamp(cand.severity.lower(), 20) or "medium"
            row.original_severity = _clamp((cand.original_severity or cand.severity).lower(), 20)
            row.title = _clamp(cand.title, 500) or "Untitled finding"
            row.description = _clean_pg_value(cand.summary or cand.title)
            row.file_path = _clamp(cand.file_path, 500)
            row.line_start = cand.line_start
            row.line_end = cand.line_end
            row.function_name = _clamp(cand.symbol_name, 255)
            row.code_snippet = _clean_pg_value(primary_snippet)
            row.cwe_id = _clamp(cand.cwe_id, 32)
            row.evidence_chain = chain_dicts
            row.hard_gate_passed = cand.hard_gate_passed
            row.critic_verdict = _clamp(cand.critic_verdict, 32)
            row.critic_confidence = cand.critic_confidence
            row.critic_reasoning = _clean_pg_value(cand.critic_reasoning)
            row.counter_evidence = _clean_pg_value(list(cand.counter_evidence))
            row.attack_preconditions = _clean_pg_value(preconditions) or None
            row.verification_tier = (
                _clamp(cand.verification_tier or VerificationTier.UNVERIFIED, 32)
                or VerificationTier.UNVERIFIED
            )
            row.is_verified = is_verified
            row.status = _clamp(status, 30) or FindingStatus.NEW
            row.has_poc = bool(cand.poc_script)
            row.poc_code = _clean_pg_value(cand.poc_script)
            row.poc_output = _clean_pg_value(cand.poc_output)
            row.poc_steps = (
                _clean_pg_value(list(cand.reproduction_steps)) if cand.reproduction_steps else None
            )
            row.suggestion = _clean_pg_value(cand.remediation_guide)
            row.fix_description = _clean_pg_value(cand.remediation_guide)
            row.fix_code = _clean_pg_value(cand.fix_diff)
            row.slice_id = slice_id_map.get(cand.slice_id) if cand.slice_id else None
            row.signal_id = signal_id_map.get(cand.signal_id) if cand.signal_id else None
            row.fingerprint = _clamp(cand.fingerprint or row.generate_fingerprint(), 64)
            row.finding_metadata = _clean_pg_value(
                {
                    "candidate_id": cand.finding_id,
                    "author_agent_id": cand.author_agent_id,
                    "verification_status": cand.verification_status,
                    "hard_gate_errors": list(cand.hard_gate_errors),
                }
            )
            if is_verified and row.verified_at is None:
                row.verified_at = datetime.now(UTC)
            finding_id_map[cand.finding_id] = row.id

        # Link triaged signals to persisted finding IDs
        for sig in snapshot.signals:
            if sig.linked_finding_id and sig.linked_finding_id in finding_id_map:
                sig_row = existing_signals.get(sig.signal_id)
                if sig_row is not None:
                    sig_row.linked_finding_id = finding_id_map[sig.linked_finding_id]

        # 4. Sync blackboard notes
        notes = snapshot.blackboard_notes or {}
        defenses_map = notes.get("defense_primitives") or notes.get("defenses") or {}
        delta = ((checkpoint or {}).get("metadata") or {}).get("blackboard_delta")
        await _sync_notes(db, task_id, notes, delta)

        # 5. Upsert AgentTreeNodes
        existing_nodes = {
            row.agent_id: row
            for row in (
                await db.execute(select(AgentTreeNode).where(AgentTreeNode.task_id == task_id))
            )
            .scalars()
            .all()
        }
        for node in snapshot.agent_nodes:
            aid = _clamp(node.agent_id, 50) or node.agent_id[:50]
            _write_node(db, task_id, node, existing_nodes.get(aid), slice_id_map.get(node.slice_id))
            if node.agent_id == "orchestrator":
                plan = task.audit_plan or {}
                task.audit_plan = {
                    **plan,
                    "active_duration_ms": max(
                        int(plan.get("active_duration_ms") or 0), int(node.duration_ms or 0)
                    ),
                    # The active total includes this sample. Interpolate only time after it.
                    "run_started_at": sampled_at.isoformat()
                    if snapshot.status == "running"
                    else plan.get("run_started_at"),
                }

        # 6. Update AgentTask aggregates
        active_findings = [
            f for f in snapshot.findings if f.critic_verdict != CriticVerdict.REJECTED_FP
        ]
        rejected_findings = [
            f for f in snapshot.findings if f.critic_verdict == CriticVerdict.REJECTED_FP
        ]
        analyzed_files = {
            path for s in snapshot.slices if s.status == "completed" for path in s.target_files
        }
        files_with_findings = {f.file_path for f in active_findings if f.file_path}

        task.status = _STATUS_MAP.get(snapshot.status, AgentTaskStatus.RUNNING)
        task.current_phase = snapshot.phase
        task.current_step = f"阶段: {snapshot.phase}"
        task.repo_stats = _clean_pg_value(snapshot.repo_stats)
        task.attack_surface_summary = {
            "languages": (snapshot.repo_stats or {}).get("languages", {}),
            "entrypoints_count": sum(len(s.entry_points) for s in snapshot.slices),
            "defenses_count": len(defenses_map),
            "warnings": _clean_pg_value(list(snapshot.warnings)),
        }
        task.total_files = int((snapshot.repo_stats or {}).get("total_files", 0) or 0)
        task.indexed_files = task.total_files
        task.analyzed_files = len(analyzed_files)
        task.files_with_findings = len(files_with_findings)
        task.slices_total = snapshot.coverage.slices_total
        task.slices_completed = snapshot.coverage.slices_completed
        task.signals_total = snapshot.coverage.signals_total
        task.signals_triaged = snapshot.coverage.signals_triaged

        task.findings_count = len(active_findings)
        task.verified_count = sum(
            1 for f in active_findings if f.verification_status == "confirmed"
        )
        task.false_positive_count = len(rejected_findings)
        task.findings_rejected_fp = len(rejected_findings)
        task.critical_count = sum(1 for f in active_findings if f.severity.lower() == "critical")
        task.high_count = sum(1 for f in active_findings if f.severity.lower() == "high")
        task.medium_count = sum(1 for f in active_findings if f.severity.lower() == "medium")
        task.low_count = sum(1 for f in active_findings if f.severity.lower() == "low")

        task.total_iterations = sum(n.iterations for n in snapshot.agent_nodes)
        task.tool_calls_count = sum(n.tool_calls for n in snapshot.agent_nodes)
        task.tokens_prompt = snapshot.usage.prompt_tokens
        task.tokens_completion = snapshot.usage.completion_tokens
        task.tokens_cached = snapshot.usage.cached_tokens
        task.tokens_used = snapshot.usage.total_tokens
        task.estimated_cost_usd = snapshot.usage.cost_usd
        if snapshot.security_score is not None:
            task.security_score = float(snapshot.security_score)
            task.quality_score = float(snapshot.security_score)
        else:
            task.security_score = None
        if snapshot.error:
            task.error_message = _clean_pg_value(snapshot.error)
        elif snapshot.status == "budget_exhausted":
            budget_cap = f" / {task.token_budget:,}" if task.token_budget else ""
            task.error_message = (
                f"Token 预算已耗尽（已消耗 {task.tokens_used:,}{budget_cap}），"
                f"已完成 {task.slices_completed}/{task.slices_total} 个切片；"
                "可点击断点续跑继续审计。"
            )
        elif snapshot.status == "partial":
            task.error_message = "审计尚未完整完成，可点击断点续跑继续审计。"
        else:
            task.error_message = None
        if (
            task.status
            in {
                AgentTaskStatus.COMPLETED,
                AgentTaskStatus.FAILED,
                AgentTaskStatus.CANCELLED,
            }
            and task.completed_at is None
        ):
            task.completed_at = datetime.now(UTC)

        if checkpoint is not None:
            await _add_checkpoint(db, task, checkpoint)
        await db.commit()


async def _last_write_budget(db, agent_id: str, scope) -> dict | None:
    # A completed agent's terminal write contains its final settled call ledger.
    data = await db.scalar(
        select(AgentCheckpoint.state_data)
        .where(
            *scope,
            AgentCheckpoint.agent_id == agent_id,
            AgentCheckpoint.checkpoint_type == "write_result",
        )
        .order_by(AgentCheckpoint.created_at.desc(), AgentCheckpoint.id.desc())
        .limit(1)
    )
    return json.loads(data).get("budget") if data else None


async def _state_from_tables(db, task: AgentTask) -> dict:
    """Recover the original blackboard identities from pre-journal v2 rows."""

    async def rows(model):
        return (await db.scalars(select(model).where(model.task_id == task.id))).all()

    def fields(row, model):
        return {
            name: getattr(row, name)
            for name in model.model_fields
            if getattr(row, name, None) is not None
        }

    slices = await rows(AuditSlice)
    signals = await rows(AuditSastSignal)
    findings = await rows(AgentFinding)
    slice_keys = {s.id: s.slice_key for s in slices}
    assigned_slices = {s.assigned_agent_id: s.slice_key for s in slices if s.assigned_agent_id}
    signal_keys = {s.id: (s.raw_metadata or {}).get("signal_id", s.id) for s in signals}
    finding_keys = {f.id: (f.finding_metadata or {}).get("candidate_id", f.id) for f in findings}
    board = {
        "task_id": task.id,
        "slices": {},
        "signals": {},
        "findings": {},
        "defense_primitives": {},
        "function_summaries": {},
        "custom_rules": [],
        "entry_points": [],
    }
    for s in slices:
        board["slices"][s.slice_key] = {
            **fields(s, board_models.AuditSlice),
            "slice_id": s.slice_key,
        }
    board["entry_points"] = list(dict.fromkeys(p for s in slices for p in s.entry_points or []))
    for s in signals:
        key = signal_keys[s.id]
        board["signals"][key] = {
            **fields(s, board_models.SastSignal),
            "signal_id": key,
            "cluster_key": s.cluster_key or s.rule_id,
            "line_start": s.line_start or 1,
            "line_end": s.line_end or s.line_start or 1,
            "linked_finding_id": (s.raw_metadata or {}).get("linked_candidate_id")
            or finding_keys.get(s.linked_finding_id),
        }
    for f in findings:
        key = finding_keys[f.id]
        meta = f.finding_metadata or {}
        board["findings"][key] = {
            **fields(f, board_models.CandidateFinding),
            "finding_id": key,
            "author_agent_id": meta.get("author_agent_id") or "hunter",
            "slice_id": slice_keys.get(f.slice_id),
            "signal_id": signal_keys.get(f.signal_id),
            "summary": f.description or "",
            "symbol_name": f.function_name,
            "remediation_guide": f.suggestion,
            "fix_diff": f.fix_code,
            "verification_status": "confirmed"
            if f.is_verified
            else meta.get("verification_status"),
            "hard_gate_errors": meta.get("hard_gate_errors", []),
            "poc_script": f.poc_code,
            "reproduction_steps": f.poc_steps or [],
        }
    for n in await rows(AuditBlackboardNote):
        if n.note_type == "defense":
            board["defense_primitives"][n.payload.get("id", n.note_key)] = n.payload
        elif n.note_type == "function_summary":
            board["function_summaries"][n.payload.get("symbol_key", n.note_key)] = n.payload
        elif n.note_type == "custom_rule":
            board["custom_rules"].append(
                {"author_agent_id": n.author_agent_id, "payload": n.payload}
            )
        elif n.note_type == "taint_spec":
            board["taint_spec"] = n.payload

    nodes, slice_checkpoints = {}, {}
    budget = AuditTokenBudget(task.token_budget)
    budget.cost_known = not task.tokens_used or task.estimated_cost_usd is not None
    budget.has_observed_cost = task.estimated_cost_usd is not None
    for n in await rows(AgentTreeNode):
        ckpt = n.checkpoint_state or {}
        key = slice_keys.get(n.slice_id) or ckpt.get("slice_id") or assigned_slices.get(n.agent_id)
        values = fields(n, AgentTreeNodeRecord)
        values.update(
            role=n.role or n.agent_type, name=n.agent_name, slice_id=key, checkpoint_state=ckpt
        )
        nodes[n.agent_id] = AgentTreeNodeRecord(**values).model_dump()
        if n.status == "completed" and ckpt.get("version") == 1 and not ckpt.get("budget"):
            if ledger := await _last_write_budget(
                db, n.agent_id, (AgentCheckpoint.task_id == task.id,)
            ):
                budget.restore(ledger, allow_cap_increase=True)
        if ckpt.get("version") == 1 and ckpt.get("state"):
            if ckpt.get("budget"):
                budget.restore(ckpt["budget"], allow_cap_increase=True)
            if (
                key
                and n.status != "completed"
                and board["slices"].get(key, {}).get("status") != "completed"
            ):
                slice_checkpoints[key] = {**ckpt, "status": n.status, "slice_id": key}
    # Older workers sometimes stored aggregate usage only. Add only the unrepresented spend.
    used = budget.usage
    missing = (task.tokens_used or 0) - used.total_tokens
    ledger = budget.snapshot()
    if missing > 0:
        ledger["calls"]["legacy-usage"] = {
            "agent_id": "orchestrator",
            "settled": True,
            "usage": {
                "total_tokens": missing,
                "prompt_tokens": max(0, (task.tokens_prompt or 0) - used.prompt_tokens),
                "completion_tokens": max(0, (task.tokens_completion or 0) - used.completion_tokens),
                "cached_tokens": max(0, (task.tokens_cached or 0) - used.cached_tokens),
                "cost_usd": max(0, (task.estimated_cost_usd or 0) - used.cost_usd),
            },
        }
    return {
        "version": 2,
        "phase": task.current_phase or "baseline",
        "status": task.status,
        "blackboard": board,
        "repo_stats": task.repo_stats or {},
        "p0_signals": sorted(
            {key for s in slices if s.priority == "P0" for key in s.signal_ids or []}
        ),
        "warnings": (task.attack_surface_summary or {}).get("warnings", []),
        "nodes": nodes,
        "budget": ledger,
        "slice_checkpoints": slice_checkpoints,
        "baseline_completed": bool(slices or signals or "baseline_sast" in (task.repo_stats or {})),
        "architect_completed": bool(slices),
    }


async def load_resume_state(
    session_factory, task_id: str, checkpoint_id: str | None = None
) -> dict | None:
    async with session_factory() as db:
        task = await db.get(AgentTask, task_id)
        if task is None or task.engine_version != "v2":
            return None
        scope = [AgentCheckpoint.task_id == task_id]
        selected = None
        if checkpoint_id is not None:
            selected = await db.get(AgentCheckpoint, checkpoint_id)
            if selected is None or selected.task_id != task_id:
                return None
            scope.append(AgentCheckpoint.created_at <= selected.created_at)
        revision = (task.audit_plan or {}).get("source_revision")
        if revision is not None:
            if selected is not None:
                revision = (selected.checkpoint_metadata or {}).get("source_revision")
            scope.append(
                AgentCheckpoint.checkpoint_metadata["source_revision"].as_string() == revision
            )
        newest = AgentCheckpoint.created_at.desc(), AgentCheckpoint.id.desc()
        root = selected
        if root is None or root.agent_id != "orchestrator" or root.checkpoint_type == "slice_state":
            root = await db.scalar(
                select(AgentCheckpoint)
                .where(
                    *scope,
                    AgentCheckpoint.agent_id == "orchestrator",
                    AgentCheckpoint.checkpoint_type != "slice_state",
                )
                .order_by(*newest)
                .limit(1)
            )
        if root:
            state = json.loads(root.state_data)
        else:
            state = await _state_from_tables(db, task)

        # A crash may interrupt a slice after a tool write but before its phase/slice checkpoint.
        writes = select(AgentCheckpoint.checkpoint_metadata).where(
            *scope, AgentCheckpoint.checkpoint_type.in_(("write_result", "slice_state"))
        )
        scope.append(AgentCheckpoint.agent_id != "orchestrator")
        journal_scope = list(scope)
        if root:
            after_root = AgentCheckpoint.created_at > root.created_at
            writes = writes.where(after_root)
            # A sibling's last live intent/turn can precede the root that omitted its conversation.
            running = [
                aid
                for aid, n in state.get("nodes", {}).items()
                if aid != "orchestrator"
                and n.get("status", "running") == "running"
                and not (n.get("checkpoint_state") or {}).get("state")
            ]
            journal_scope.append(or_(after_root, AgentCheckpoint.agent_id.in_(running)))
        deltas = []
        elapsed = 0
        history = await db.stream_scalars(writes.order_by(*newest))
        try:
            async for meta in history:
                if meta:
                    elapsed = max(elapsed, meta.get("active_duration_ms", 0))
                if meta and "blackboard" in meta:
                    state["blackboard"] = meta["blackboard"]
                    break
                if meta and "blackboard_delta" in meta:
                    deltas.append(meta["blackboard_delta"])
        finally:
            await history.close()
        for delta in reversed(deltas):
            apply_blackboard_delta(state["blackboard"], delta)
        ranked = (
            select(
                AgentCheckpoint.id,
                func.row_number()
                .over(partition_by=AgentCheckpoint.agent_id, order_by=newest)
                .label("rank"),
            )
            .where(*journal_scope)
            .subquery()
        )
        latest = await db.scalars(
            select(AgentCheckpoint)
            .join(ranked, ranked.c.id == AgentCheckpoint.id)
            .where(ranked.c.rank == 1)
            .order_by(AgentCheckpoint.created_at)
        )
        budget = AuditTokenBudget(task.token_budget)
        if state.get("budget"):
            budget.restore(state["budget"], allow_cap_increase=True)
        slice_checkpoints = state.setdefault("slice_checkpoints", {})
        for row in latest:
            ckpt = json.loads(row.state_data)
            node = _checkpoint_node(
                {**row.to_dict(), "metadata": row.checkpoint_metadata, "state_data": ckpt}
            )
            state.setdefault("nodes", {})[node.agent_id] = node.model_dump()
            ledger = ckpt.get("budget")
            if row.checkpoint_type == "completed" and not ledger:
                ledger = await _last_write_budget(db, node.agent_id, scope)
            if ledger:
                budget.restore(ledger, allow_cap_increase=True)
            if node.slice_id and row.status == "completed":
                slice_checkpoints.pop(node.slice_id, None)
            elif node.slice_id:
                slice_checkpoints[node.slice_id] = ckpt
        for key, item in state.get("blackboard", {}).get("slices", {}).items():
            if item["status"] == "completed":
                slice_checkpoints.pop(key, None)
        root_node = state.get("nodes", {}).get("orchestrator")
        if root_node is not None:
            # A write result may have synchronized a newer duration than the last root checkpoint.
            if checkpoint_id is None:
                elapsed = max(elapsed, int((task.audit_plan or {}).get("active_duration_ms") or 0))
            root_node["duration_ms"] = max(root_node.get("duration_ms") or 0, elapsed)
        state["budget"] = budget.snapshot()
        return state


def _keep_committed_progress(selected: dict, latest: dict) -> dict:
    """Use the selected conversation where work is outstanding, keeping later writes and charges."""
    if latest.get("source_revision") != selected.get("source_revision") or (
        latest.get("source_fingerprint")
        and selected.get("source_fingerprint") != latest["source_fingerprint"]
    ):
        return latest
    for aid, saved in selected.get("nodes", {}).items():
        current = latest["nodes"].get(aid)
        key = saved.get("slice_id")
        ckpt = selected.get("slice_checkpoints", {}).get(key) or saved.get("checkpoint_state") or {}
        if (
            not current
            or ckpt.get("agent_id") != aid
            or ckpt.get("version") != 1
            or not ckpt.get("state")
            or current["status"] in {"completed", "superseded"}
        ):
            continue
        # Never rewind across a completed tool call or an unresolved write intent.
        current_ckpt = latest["slice_checkpoints"].get(key) or current["checkpoint_state"]
        current_state = current_ckpt.get("state", {})
        if (
            current_ckpt.get("agent_id", aid) != aid
            or current["tool_calls"] > saved["tool_calls"]
            or current_state.get("in_flight_write")
        ):
            continue
        latest["nodes"][aid] = saved
        if key in latest["slice_checkpoints"]:
            latest["slice_checkpoints"][key] = ckpt
    return latest


async def _load_user_config_bundle(
    session_factory: Callable, user_id: str | None
) -> dict[str, Any]:
    if not user_id:
        return {"llmConfig": {}, "otherConfig": {}}
    async with session_factory() as db:
        result = await db.execute(select(UserConfig).where(UserConfig.user_id == user_id))
        row = result.scalar_one_or_none()
        if row is None:
            return {"llmConfig": {}, "otherConfig": {}}
        try:
            llm_cfg = decrypt_config(json.loads(row.llm_config or "{}"), SENSITIVE_LLM_FIELDS)
        except Exception:
            llm_cfg = {}
        try:
            other_cfg = decrypt_config(json.loads(row.other_config or "{}"), SENSITIVE_OTHER_FIELDS)
        except Exception:
            other_cfg = {}
        return {"llmConfig": llm_cfg, "otherConfig": other_cfg}


async def _claim_run(session_factory, task_id, run_id, *, resume, scheduled):
    eligible = AgentTask.status.in_([AgentTaskStatus.PENDING])
    if resume:
        eligible = (AgentTask.status == AgentTaskStatus.RUNNING) & AgentTask.audit_plan[
            "resume_requested"
        ].as_boolean()
        if not scheduled:
            eligible = or_(
                eligible,
                AgentTask.status.in_(
                    [
                        AgentTaskStatus.FAILED,
                        AgentTaskStatus.CANCELLED,
                        AgentTaskStatus.PAUSED,
                        AgentTaskStatus.COMPLETED,
                    ]
                ),
            )
    now = datetime.now(UTC)
    async with session_factory() as db:
        task = await db.scalar(
            update(AgentTask)
            .where(
                AgentTask.id == task_id,
                AgentTask.engine_version == "v2",
                eligible,
            )
            .values(
                status=AgentTaskStatus.RUNNING,
                started_at=func.coalesce(AgentTask.started_at, now),
                completed_at=None,
                error_message=None,
            )
            .returning(AgentTask)
        )
        if task is None:
            return None
        plan = dict(task.audit_plan or {})
        queued = plan.pop("resume_requested", False)
        checkpoint_id = plan.pop("requested_checkpoint_id", None)
        active = plan.get("active_duration_ms")
        if active is None and resume:
            active = await db.scalar(
                select(AgentTreeNode.duration_ms).where(
                    AgentTreeNode.task_id == task_id, AgentTreeNode.agent_id == "orchestrator"
                )
            )
        task.audit_plan = {
            **plan,
            **worker_identity(),
            "run_id": run_id,
            "auto_retry_count": plan.get("auto_retry_count", 0),
            "run_started_at": now.isoformat(),
            "active_duration_ms": int(active or 0),
        }
        if not resume:
            task.current_phase = "baseline"
        last_sequence = await db.scalar(
            select(func.max(AgentEvent.sequence)).where(AgentEvent.task_id == task_id)
        )
        await db.commit()
        return task, queued, checkpoint_id, last_sequence or 0


async def _pin_source(session_factory, task_id, run_id, fingerprint, resume_state):
    """Replace source-bound materializations and anchor replay atomically on a revision change."""
    async with session_factory() as db:
        task = await locked_run_task(db, task_id, run_id)
        if task is None:
            raise asyncio.CancelledError
        plan = task.audit_plan or {}
        if plan.get("source_fingerprint") == fingerprint:
            return resume_state, None
        previous = plan.get("source_fingerprint") or (resume_state or {}).get("source_fingerprint")
        task.audit_plan = {**plan, "source_fingerprint": fingerprint}
        warning = None
        board = (resume_state or {}).get("blackboard", {})
        unpinned = (
            not previous
            and resume_state
            and (
                plan.get("checkpoint_count")
                or resume_state.get("baseline_completed")
                or resume_state.get("architect_completed")
                or resume_state.get("repo_stats")
                or resume_state.get("nodes")
                or any((board.get("taint_spec") or {}).values())
                or any(
                    value
                    for key, value in board.items()
                    if key not in {"task_id", "version", "taint_spec"}
                )
            )
        )
        if (previous and previous != fingerprint) or unpinned:
            warning = (
                f"Source fingerprint changed from {previous} to {fingerprint}."
                if previous
                else "The previous checkpoint has no source fingerprint."
            )
            warning += " Restarting the audit on the current source."
            for model in (
                AgentFinding,
                AuditSastSignal,
                AgentTreeNode,
                AuditSlice,
                AuditBlackboardNote,
            ):
                await db.execute(delete(model).where(model.task_id == task_id))
            task.repo_stats, task.attack_surface_summary = {}, {"warnings": [warning]}
            task.current_phase, task.current_step = "baseline", None
            task.security_score, task.quality_score = None, 0.0
            task.total_files = task.indexed_files = task.analyzed_files = (
                task.files_with_findings
            ) = 0
            task.slices_total = task.slices_completed = task.signals_total = (
                task.signals_triaged
            ) = 0
            task.findings_count = task.verified_count = task.false_positive_count = (
                task.findings_rejected_fp
            ) = 0
            task.critical_count = task.high_count = task.medium_count = task.low_count = 0
            task.total_iterations = task.tool_calls_count = 0
            budget = (resume_state or {}).get("budget")
            resume_state = await _state_from_tables(db, task)
            if budget is not None:
                resume_state["budget"] = budget
            root = AgentTreeNodeRecord(
                agent_id="orchestrator",
                role="orchestrator",
                name="Audit orchestrator",
                duration_ms=plan.get("active_duration_ms") or 0,
            )
            resume_state["nodes"]["orchestrator"] = root.model_dump()
            revision = str(uuid4())
            resume_state.update(source_fingerprint=fingerprint, source_revision=revision)
            task.audit_plan = {**task.audit_plan, "source_revision": revision}
            await _add_checkpoint(
                db,
                task,
                {
                    "agent_id": root.agent_id,
                    "agent_name": root.name,
                    "agent_type": root.role,
                    "status": "running",
                    "checkpoint_type": "phase",
                    "checkpoint_name": "source_changed",
                    "state_data": resume_state,
                },
            )
        await db.commit()
        return resume_state, warning


def project_source_target(project: Project) -> dict[str, str | None]:
    """Canonical source binding so repository URL swaps cannot hijack queued or resumed tasks."""
    return {
        "source_type": project.source_type,
        "repository_type": project.repository_type,
        "repository_url": (project.repository_url or "").strip() or None,
    }


async def _authorized_worker_project(
    db: AsyncSession,
    project_id: str,
    actor_id: str,
    *,
    expected_source_target: dict[str, str | None] | None = None,
) -> tuple[Project, bool]:
    project = await db.get(Project, project_id)
    if project is None:
        raise ValueError("关联项目不存在")
    allowed, is_admin = await user_has_project_permission_by_id(
        db, project, actor_id, ProjectPermission.SCAN
    )
    if not allowed:
        raise ValueError("无权审计此项目")
    if (
        expected_source_target is not None
        and project_source_target(project) != expected_source_target
    ):
        raise ValueError("项目源码来源或仓库地址已变更，无法继续旧任务，请新建审计任务")
    return project, is_admin


async def run_v2_task_worker(
    task_id: str,
    session_factory: Callable,
    *,
    workspace_loader: Callable | None = None,
    resume: bool = False,
    checkpoint_id: str | None = None,
    scheduled_run_id: str | None = None,
) -> None:
    """Execute one v2 AgentTask end-to-end with DB synchronization and guaranteed cleanup."""
    run_id = scheduled_run_id or str(uuid4())
    claim = await _claim_run(
        session_factory, task_id, run_id, resume=resume, scheduled=scheduled_run_id is not None
    )
    if claim is None:
        return
    task, queued, requested_checkpoint, last_sequence = claim
    if queued:
        checkpoint_id = requested_checkpoint
    loader = workspace_loader or partial(
        load_project_workspace, workspace_id=run_id, with_fingerprint=True
    )
    # Only the database owner may receive local cancellation or release this slot.
    worker = _running_asyncio_tasks[task_id] = asyncio.current_task()
    cancel_event = _cancel_events[task_id] = asyncio.Event()

    async def sink(event: RuntimeEvent) -> None:
        try:
            await persist_runtime_event(session_factory, event, run_id=run_id)
        except _InactiveRun:
            cancel_event.set()
            raise

    bus = TaskEventBus(task_id, sink=sink, initial_sequence=last_sequence)
    _task_buses[task_id] = bus

    owned_adapter = None

    def task_adapter(config):
        nonlocal owned_adapter
        if owned_adapter is None:
            owned_adapter = LLMFactory.create_adapter(config, use_cache=False)
        return owned_adapter

    try:
        async with session_factory() as db:
            plan = task.audit_plan if isinstance(task.audit_plan, dict) else {}
            actor_id = plan.get("triggered_by") or task.created_by
            expected_source_target = (
                plan.get("source_target") if isinstance(plan.get("source_target"), dict) else None
            )
            project, is_admin = await _authorized_worker_project(
                db,
                task.project_id,
                actor_id,
                expected_source_target=expected_source_target,
            )
            if expected_source_target is None:
                expected_source_target = project_source_target(project)
                locked_task = await locked_run_task(db, task_id, run_id)
                if locked_task is not None:
                    locked_plan = (
                        dict(locked_task.audit_plan)
                        if isinstance(locked_task.audit_plan, dict)
                        else {}
                    )
                    locked_task.audit_plan = {
                        **locked_plan,
                        "source_target": expected_source_target,
                    }
                    await db.commit()
            auto_retry_count = plan.get("auto_retry_count", 0)

            task_meta = {
                "engine_mode": task.engine_mode or "standard",
                "audit_profile": task.audit_profile or "deep",
                "max_concurrency": task.max_concurrency or 6,
                "token_budget": task.token_budget,
                "timeout_seconds": task_timeout_seconds(task),
                "exclude_patterns": task.exclude_patterns or [],
                "target_files": task.target_files,
                "target_vulnerabilities": task.target_vulnerabilities,
                "verification_level": "static"
                if (task.verification_level or "sandbox") == "analysis_only"
                else "sandbox",
                "branch_name": task.branch_name,
                "created_by": task.created_by,
                "actor_id": actor_id,
                "source_target": expected_source_target,
            }

        user_bundle = await _load_user_config_bundle(session_factory, task_meta["actor_id"])
        other_cfg = user_bundle.get("otherConfig", {})
        ssh_private_key = None
        if project.repository_type == "gitblit" and GitSSHOperations.is_ssh_url(
            project.repository_url or ""
        ):
            ssh_private_key = decrypt_sensitive_data(other_cfg.get("sshPrivateKey", ""))
        llm_service = LLMService(user_config=user_bundle)
        llm_service.adapter_factory = task_adapter

        # The orchestrator serializes each state sync with its journal callback. Commit
        # both in one transaction, so a resumed tool result always has its board writes.
        pending_snapshot = None

        async def on_sync(snapshot: AuditPipelineResult) -> None:
            nonlocal pending_snapshot
            pending_snapshot = snapshot

        async def on_checkpoint(record: dict) -> None:
            nonlocal pending_snapshot
            snapshot, pending_snapshot = pending_snapshot, None
            if snapshot is not None and snapshot.status == "failed":
                # Only the worker knows whether another attempt will be scheduled.
                snapshot = snapshot.model_copy(update={"status": "running"})
            try:
                await persist_checkpoint(
                    session_factory, task_id, record, snapshot=snapshot, run_id=run_id
                )
            except _InactiveRun:
                cancel_event.set()
                raise

        resume_state = (
            await load_resume_state(session_factory, task_id, checkpoint_id) if resume else None
        )
        if checkpoint_id is not None:
            if resume_state is None:
                raise ValueError("检查点不存在")
            latest = await load_resume_state(session_factory, task_id)
            resume_state = _keep_committed_progress(resume_state, latest)
        automatic_resume = False
        while True:
            try:
                if cancel_event.is_set():
                    raise asyncio.CancelledError
                if automatic_resume:
                    # The retry uses the triggering user's credentials and verifies the bound source.
                    async with session_factory() as db:
                        project, is_admin = await _authorized_worker_project(
                            db,
                            project.id,
                            task_meta["actor_id"],
                            expected_source_target=task_meta["source_target"],
                        )
                workspace = await loader(
                    project,
                    task_id,
                    branch_name=task_meta["branch_name"],
                    github_token=repository_token("github", other_cfg, is_superuser=is_admin),
                    gitlab_token=repository_token("gitlab", other_cfg, is_superuser=is_admin),
                    gitea_token=repository_token("gitea", other_cfg, is_superuser=is_admin),
                    bitbucket_token=repository_token("bitbucket", other_cfg, is_superuser=is_admin),
                    gitblit_token=repository_token("gitblit", other_cfg, is_superuser=is_admin),
                    ssh_private_key=ssh_private_key,
                    cancel_check=cancel_event.is_set,
                )
                if isinstance(workspace, tuple):
                    project_root, fingerprint = workspace
                else:
                    project_root = workspace
                    fingerprint = await asyncio.to_thread(workspace_fingerprint, Path(project_root))
                resume_state, warning = await _pin_source(
                    session_factory, task_id, run_id, fingerprint, resume_state
                )
                if warning:
                    await bus.publish(
                        RuntimeEvent(
                            task_id=task_id,
                            agent_id="orchestrator",
                            agent_role="orchestrator",
                            phase="baseline",
                            event_type="warning",
                            message=warning,
                        )
                    )
                timeouts = llm_service.get_agent_timeout_config()
                pipeline_cfg = AuditPipelineConfig(
                    agent_timeout_seconds=timeouts["sub_agent_timeout"],
                    tool_timeout_seconds=timeouts["tool_timeout"],
                    project_root=Path(project_root),
                    task_id=task_id,
                    run_id=run_id,
                    audit_profile=task_meta["audit_profile"],
                    engine_mode=task_meta["engine_mode"],
                    verification_level=task_meta["verification_level"],
                    max_concurrency=task_meta["max_concurrency"],
                    token_budget=task_meta["token_budget"],
                    timeout_seconds=task_meta["timeout_seconds"],
                    resume_state=resume_state,
                    exclude_patterns=task_meta["exclude_patterns"],
                    target_files=task_meta["target_files"],
                    target_vulnerabilities=task_meta["target_vulnerabilities"],
                    raise_on_error=True,
                    automatic_resume=automatic_resume,
                )
                await run_standalone_audit(
                    pipeline_cfg,
                    llm_service,
                    event_bus=bus,
                    cancel_event=cancel_event,
                    on_state_sync=on_sync,
                    on_checkpoint=on_checkpoint,
                )
                break
            except Exception as exc:
                if cancel_event.is_set():
                    raise asyncio.CancelledError from exc
                if isinstance(exc, LLMError):
                    fatal = FatalLLMError.from_provider(exc, llm_service.config)
                    if fatal is not None:
                        raise fatal from None
                if auto_retry_count >= 1 or not is_recoverable_error(exc):
                    raise
                auto_retry_count = 1
                automatic_resume = True
                async with session_factory() as db:
                    task = await locked_run_task(db, task_id, run_id)
                    if task is None:
                        raise asyncio.CancelledError from exc
                    task.audit_plan = {**(task.audit_plan or {}), "auto_retry_count": 1}
                    task.status, task.error_message, task.completed_at = (
                        AgentTaskStatus.RUNNING,
                        None,
                        None,
                    )
                    await db.commit()
                await bus.publish(
                    RuntimeEvent(
                        task_id=task_id,
                        agent_id="orchestrator",
                        agent_role="orchestrator",
                        phase="reporting",
                        event_type="warning",
                        message="任务发生异常中断，正在从最近检查点自动断点重试 (1/1)...",
                    )
                )
                resume_state = await load_resume_state(session_factory, task_id)
    except asyncio.CancelledError:
        async with session_factory() as db:
            task = await locked_run_task(db, task_id, run_id)
            if task is not None:
                task.status = AgentTaskStatus.CANCELLED
                task.completed_at = datetime.now(UTC)
                await db.commit()
        await bus.publish(
            RuntimeEvent(
                task_id=task_id,
                agent_id="orchestrator",
                agent_role="orchestrator",
                phase="reporting",
                event_type="error",
                message="任务已取消",
                payload={"status": "cancelled"},
            )
        )
        raise
    except Exception as exc:
        logger.exception("v2 audit task %s failed: %s", task_id, exc)
        state = await load_resume_state(session_factory, task_id)
        async with session_factory() as db:
            task = await locked_run_task(db, task_id, run_id)
            if task is None:
                return
            task.status = AgentTaskStatus.FAILED
            task.error_message = _clean_pg_value(str(exc)) or type(exc).__name__
            task.completed_at = datetime.now(UTC)
            if state is not None:
                state.update(status="failed", error=str(exc) or type(exc).__name__)
                state["nodes"] = {
                    aid: AgentTreeNodeRecord.model_validate(n).orchestrator_checkpoint()
                    for aid, n in state.get("nodes", {}).items()
                }
                await _add_checkpoint(
                    db,
                    task,
                    {
                        "agent_id": "orchestrator",
                        "agent_name": "Audit orchestrator",
                        "agent_type": "orchestrator",
                        "status": "failed",
                        "checkpoint_type": "error",
                        "checkpoint_name": "worker_error",
                        "state_data": state,
                    },
                )
            await db.commit()
        await bus.publish(
            RuntimeEvent(
                task_id=task_id,
                agent_id="orchestrator",
                agent_role="orchestrator",
                phase="reporting",
                event_type="error",
                message=str(exc) or type(exc).__name__,
                payload={"status": "failed"},
            )
        )
    finally:
        try:
            if owned_adapter is not None:
                await owned_adapter.close()
        except Exception:
            logger.warning(
                "Could not close the v2 model adapter for task %s", task_id, exc_info=True
            )
        finally:
            cleanup_workspace(run_id)
            if _task_buses.get(task_id) is bus:
                _task_buses.pop(task_id)
            if _cancel_events.get(task_id) is cancel_event:
                _cancel_events.pop(task_id)
            if _running_asyncio_tasks.get(task_id) is worker:
                _running_asyncio_tasks.pop(task_id)


_EVENT_EXPORT_BATCH_SIZE = 250


def _activity_log_query(task_id: str, agent_id: str | None):
    def recorded(key: str):
        return func.coalesce(
            func.nullif(AgentEvent.payload[key].as_string(), ""),
            func.nullif(AgentEvent.event_metadata[key].as_string(), ""),
        )

    stored_id = func.coalesce(func.nullif(AgentEvent.agent_id, ""), recorded("agent_id"))
    stored_name = func.coalesce(recorded("agent_name"), recorded("agent"))
    actor = func.coalesce(stored_id, stored_name)
    # LiveTrace maps a legacy name to a tree ID only if that name identifies one agent.
    unique_names = (
        select(AgentTreeNode.agent_name, func.min(AgentTreeNode.agent_id).label("agent_id"))
        .where(AgentTreeNode.task_id == task_id)
        .group_by(AgentTreeNode.agent_name)
        .having(func.count() == 1)
        .subquery()
    )
    resolved_id = func.coalesce(AgentTreeNode.agent_id, unique_names.c.agent_id, stored_id)
    query = (
        select(
            AgentEvent.sequence,
            AgentEvent.created_at.label("timestamp"),
            AgentEvent.event_type,
            AgentEvent.phase,
            resolved_id.label("agent_id"),
            func.coalesce(stored_name, AgentTreeNode.agent_name, unique_names.c.agent_name).label(
                "agent_name"
            ),
            AgentEvent.message,
            AgentEvent.tool_name,
            AgentEvent.tool_input,
            AgentEvent.tool_output,
            AgentEvent.tool_duration_ms,
            AgentEvent.tokens_used,
            AgentEvent.event_metadata.label("metadata"),
        )
        .select_from(AgentEvent)
        .outerjoin(
            AgentTreeNode, and_(AgentTreeNode.task_id == task_id, AgentTreeNode.agent_id == actor)
        )
        .outerjoin(unique_names, unique_names.c.agent_name == actor)
        .where(AgentEvent.task_id == task_id)
    )
    if agent_id is not None:
        query = query.where(func.coalesce(resolved_id, stored_name) == agent_id)
    # The count and cursor see the same rows even when a running audit appends events.
    total = query.with_only_columns(func.count()).correlate(None).scalar_subquery()
    return query.add_columns(total.label("total_events")).order_by(
        AgentEvent.sequence.asc(), AgentEvent.id.asc()
    )


def _backticks(text: str, minimum: int) -> str:
    longest = max((len(match[0]) for match in re.finditer(r"`+", text)), default=0)
    return "`" * max(minimum, longest + 1)


def _log_inline(value: Any) -> str:
    if value is None or value == "":
        return "—"
    text = " ".join(str(value).splitlines())
    fence = _backticks(text, 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _markdown_log_event(event: dict[str, Any]) -> str:
    agent = _log_inline(event["agent_name"] or event["agent_id"])
    if event["agent_id"] and event["agent_name"] and event["agent_name"] != event["agent_id"]:
        agent += f" ({_log_inline(event['agent_id'])})"
    lines = [
        f"\n## Event #{event['sequence']} — {_log_inline(event['event_type'])}\n",
        f"- Timestamp: {_log_inline(event['timestamp'])}",
        f"- Phase: {_log_inline(event['phase'])}",
        f"- Agent: {agent}",
    ]
    if event["tool_name"] is not None:
        lines.append(f"- Tool: {_log_inline(event['tool_name'])}")
    if event["tool_duration_ms"] is not None:
        lines.append(f"- Duration: {event['tool_duration_ms']} ms")
    if event["tokens_used"] is not None:
        lines.append(f"- Tokens used: {event['tokens_used']}")
    for field, label in (
        ("message", "Message"),
        ("tool_input", "Tool input"),
        ("tool_output", "Tool output"),
        ("metadata", "Metadata"),
    ):
        value = event[field]
        if value is not None:
            is_text = isinstance(value, str)
            content = value if is_text else json.dumps(value, ensure_ascii=False, indent=2)
            fence = _backticks(content, 3)
            lines.extend(
                ["", f"**{label}**", "", fence + ("text" if is_text else "json"), content, fence]
            )
    return "\n".join(lines) + "\n"


async def stream_activity_log(
    db: AsyncSession,
    task: AgentTask,
    format: Literal["json", "markdown"],
    agent_id: str | None,
) -> AsyncIterator[str]:
    query = _activity_log_query(task.id, agent_id).execution_options(
        yield_per=_EVENT_EXPORT_BATCH_SIZE
    )
    rows = (await db.stream(query)).mappings()
    try:
        row = await anext(rows, None)
        metadata = redact_log_value(
            {
                "task_id": task.id,
                "task_status": task.status,
                "exported_at": datetime.now(UTC).isoformat(),
                "filter_agent_id": agent_id,
                "total_events": row["total_events"] if row else 0,
            }
        )
        if format == "json":
            yield '{"metadata": ' + json.dumps(metadata, ensure_ascii=False) + ', "events": ['
        else:
            yield (
                "# DeepAudit Activity Log\n\n"
                f"- Task ID: {_log_inline(metadata['task_id'])}\n"
                f"- Status: {_log_inline(metadata['task_status'])}\n"
                f"- Exported at: {_log_inline(metadata['exported_at'])}\n"
                f"- Agent filter: {_log_inline(metadata['filter_agent_id']) if agent_id is not None else 'All agents'}\n"
                f"- Total events: {metadata['total_events']}\n"
            )
        separator = "\n"
        while row is not None:
            event = dict(row)
            del event["total_events"]
            timestamp = event["timestamp"]
            if timestamp is not None:
                event["timestamp"] = (
                    timestamp if timestamp.tzinfo else timestamp.replace(tzinfo=UTC)
                ).isoformat()
            event = redact_log_value(event)
            if format == "json":
                yield separator + json.dumps(event, ensure_ascii=False)
                separator = ",\n"
            else:
                yield _markdown_log_event(event)
            row = await anext(rows, None)
        if format == "json":
            yield "\n]}\n"
    finally:
        await rows.close()


def build_json_report(
    task: AgentTask, project_name: str, findings: list[AgentFinding]
) -> dict[str, Any]:
    """Build structured JSON audit report covering both v2 evidence chains and legacy v1 rows."""
    active = [f for f in findings if f.critic_verdict != CriticVerdict.REJECTED_FP]
    rejected = [f for f in findings if f.critic_verdict == CriticVerdict.REJECTED_FP]
    duration = (
        int((task.completed_at - task.started_at).total_seconds())
        if task.completed_at and task.started_at
        else None
    )

    def norm_sev(sev: str | None) -> str:
        return (sev or "").strip().lower()

    return {
        "report_metadata": {
            "task_id": task.id,
            "project_id": task.project_id,
            "project_name": project_name,
            "engine_version": task.engine_version or "v1",
            "engine_mode": task.engine_mode or "standard",
            "audit_profile": task.audit_profile or "standard",
            "generated_at": datetime.now(UTC).isoformat(),
            "task_status": task.status,
            "duration_seconds": duration,
        },
        "summary": {
            "security_score": task.security_score,
            "total_files_analyzed": task.analyzed_files or 0,
            "total_findings": len(active),
            "verified_findings": sum(1 for f in active if f.is_verified),
            "findings_rejected_fp": len(rejected),
            "slices_total": task.slices_total or 0,
            "slices_completed": task.slices_completed or 0,
            "signals_total": task.signals_total or 0,
            "signals_triaged": task.signals_triaged or 0,
            "severity_distribution": {
                "critical": sum(1 for f in active if norm_sev(f.severity) == "critical"),
                "high": sum(1 for f in active if norm_sev(f.severity) == "high"),
                "medium": sum(1 for f in active if norm_sev(f.severity) == "medium"),
                "low": sum(1 for f in active if norm_sev(f.severity) == "low"),
            },
            "agent_metrics": {
                "total_iterations": task.total_iterations or 0,
                "tool_calls": task.tool_calls_count or 0,
                "tokens_used": task.tokens_used or 0,
                "tokens_prompt": task.tokens_prompt or 0,
                "tokens_completion": task.tokens_completion or 0,
                "tokens_cached": task.tokens_cached or 0,
                "estimated_cost_usd": task.estimated_cost_usd,
            },
        },
        "findings": [
            {
                "id": f.id,
                "title": f.title,
                "severity": f.severity,
                "original_severity": f.original_severity,
                "vulnerability_type": f.vulnerability_type,
                "cwe_id": f.cwe_id,
                "description": f.description,
                "file_path": f.file_path,
                "line_start": f.line_start,
                "line_end": f.line_end,
                "code_snippet": f.code_snippet,
                "status": f.status,
                "is_verified": bool(f.is_verified),
                "verification_tier": f.verification_tier,
                "hard_gate_passed": f.hard_gate_passed,
                "critic_verdict": f.critic_verdict,
                "critic_confidence": f.critic_confidence,
                "critic_reasoning": f.critic_reasoning,
                "evidence_chain": f.evidence_chain or [],
                "attack_preconditions": f.attack_preconditions,
                "suggestion": f.suggestion,
                "fix_code": f.fix_code,
            }
            for f in active
        ],
    }


_SARIF_LEVELS = {"critical": "error", "high": "error", "medium": "warning"}


def build_sarif_report(task: AgentTask, findings: list[AgentFinding]) -> dict[str, Any]:
    """Build a SARIF 2.1.0 log so vulnerability management platforms can import findings."""
    active = [f for f in findings if f.critic_verdict != CriticVerdict.REJECTED_FP]
    rules: dict[str, dict[str, Any]] = {}
    results = []
    for f in active:
        rule_id = f.vulnerability_type or "unknown"
        rule = rules.setdefault(
            rule_id, {"id": rule_id, "name": rule_id, "properties": {"tags": ["security"]}}
        )
        if f.cwe_id and f.cwe_id not in rule["properties"]["tags"]:
            rule["properties"]["tags"].append(f.cwe_id)
        result: dict[str, Any] = {
            "ruleId": rule_id,
            "level": _SARIF_LEVELS.get((f.severity or "").strip().lower(), "note"),
            "message": {"text": f.title or f.description or rule_id},
            "properties": {
                "finding_id": f.id,
                "severity": f.severity,
                "cwe_id": f.cwe_id,
                "is_verified": bool(f.is_verified),
            },
        }
        if f.file_path:
            location: dict[str, Any] = {"artifactLocation": {"uri": f.file_path}}
            # SARIF lines are 1-based; leave the region out when the line is unknown.
            if f.line_start and f.line_start > 0:
                region = {"startLine": f.line_start}
                if f.line_end and f.line_end >= f.line_start:
                    region["endLine"] = f.line_end
                location["region"] = region
            result["locations"] = [{"physicalLocation": location}]
        results.append(result)
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "DeepAudit",
                        "informationUri": "https://github.com/lintsinghua/DeepAudit",
                        "rules": list(rules.values()),
                    }
                },
                "automationDetails": {"id": f"deepaudit/{task.id}"},
                "results": results,
            }
        ],
    }


def _fenced_code_block(content: str, language: str = "") -> list[str]:
    text = str(content)
    fence = _backticks(text, 3)
    return [f"{fence}{language}", text, fence]


def build_markdown_report(
    task: AgentTask, project_name: str, findings: list[AgentFinding], *, locale: str = "zh"
) -> str:
    """Build rich Markdown audit report with cross-file evidence chains and Critic verdicts."""
    t = ReportLocale(locale)
    scope = (
        t("定向深扫", "Targeted Scan")
        if task.target_files
        else t("全仓深扫", "Full Repository Scan")
    )
    active = [f for f in findings if f.critic_verdict != CriticVerdict.REJECTED_FP]
    rejected_count = sum(1 for f in findings if f.critic_verdict == CriticVerdict.REJECTED_FP)
    review = t(
        "（已验证 `{verified}`，Critic 拦截误报 `{rejected}`）",
        " (Verified `{verified}`, Rejected by Critic as false positives `{rejected}`)",
    ).format(verified=sum(1 for f in active if f.is_verified), rejected=rejected_count)
    safe_project_name = " ".join(str(project_name or "").splitlines())
    lines = [
        f"# DeepAudit {t('安全审计报告', 'Security Audit Report')} — {safe_project_name}",
        "",
        f"- **{t('任务 ID', 'Task ID')}**: `{task.id}`",
        f"- **{t('引擎版本', 'Engine Version')}**: `{task.engine_version or 'v1'}` ({task.engine_mode or 'standard'} / {scope})",
        f"- **{t('任务状态', 'Task Status')}**: `{task.status}`",
        f"- **{t('安全评分', 'Security Score')}**: `{task.security_score if task.security_score is not None else 'N/A'}`",
        f"- **{t('有效漏洞数', 'Active Findings')}**: `{len(active)}`{review}",
        f"- **{t('覆盖率', 'Coverage')}**: {t('切片', 'Slices')} `{task.slices_completed or 0}/{task.slices_total or 0}` | {t('SAST 信号', 'SAST Signals')} `{task.signals_triaged or 0}/{task.signals_total or 0}`",
        "",
        "---",
        "",
        f"## {t('漏洞明细', 'Finding Details')}",
        "",
    ]
    if task.error_message:
        lines.insert(len(lines) - 4, f"- **{t('任务提示', 'Task Note')}**: {task.error_message}")
    if not active:
        if (task.slices_completed or 0) == 0 and (task.slices_total or 0) > 0:
            lines.append(
                t(
                    "本次审计未能完成任何切片（请检查 Token 预算或错误提示），暂无有效漏洞结论。",
                    "No slices were completed. Check the token budget or error messages. No conclusion can be drawn about vulnerabilities.",
                )
            )
        else:
            lines.append(
                t(
                    "本次审计未发现有效安全漏洞。",
                    "No active security findings were identified in this audit.",
                )
            )
        return "\n".join(lines) + "\n"

    for idx, f in enumerate(active, start=1):
        loc = (
            f"{f.file_path}:{f.line_start}"
            if f.file_path and f.line_start
            else (f.file_path or "N/A")
        )
        safe_title = " ".join(str(f.title or "").splitlines())
        lines.extend(
            [
                f"### {idx}. [{(f.severity or 'low').upper()}] {safe_title}",
                "",
                f"- **{t('类型 / CWE', 'Type / CWE')}**: {_log_inline(f.vulnerability_type)}"
                + (f" ({_log_inline(f.cwe_id)})" if f.cwe_id else ""),
                f"- **{t('主位置', 'Primary Location')}**: {_log_inline(loc)}",
                f"- **{t('验证级别', 'Verification Tier')}**: `{f.verification_tier or 'unverified'}` | **{t('Critic 裁决', 'Critic Verdict')}**: `{f.critic_verdict or 'N/A'}`",
                "",
            ]
        )
        if f.description:
            lines.extend([f"**{t('漏洞说明', 'Description')}**: {f.description}", ""])
        if f.critic_reasoning:
            lines.extend(
                [f"**{t('红蓝对抗审查结论', 'Adversarial Review')}**: {f.critic_reasoning}", ""]
            )
        chain = f.evidence_chain or []
        if chain:
            lines.append(f"**{t('跨文件证据链', 'Cross-File Evidence Chain')}**:")
            lines.append("")
            for step in chain:
                step_num = step.get("step", "")
                role = step.get("role", "propagator")
                spath = step.get("file_path", "")
                sline = step.get("line_start", "")
                sym = f" {_log_inline(step['symbol'])}" if step.get("symbol") else ""
                expl = step.get("explanation", "")
                lines.append(
                    f"{step_num}. **[{role}]** {_log_inline(f'{spath}:{sline}')}{sym} — {expl}"
                )
                if step.get("code_snippet"):
                    lines.extend(_fenced_code_block(str(step["code_snippet"])))
            lines.append("")
        elif f.code_snippet:
            lines.extend([*_fenced_code_block(f.code_snippet), ""])
        if f.suggestion:
            lines.extend([f"**{t('修复建议', 'Remediation')}**: {f.suggestion}", ""])
        if f.fix_code:
            lines.extend(
                [f"**{t('修复补丁', 'Patch')}**:", *_fenced_code_block(f.fix_code, "diff"), ""]
            )
        lines.append("---")
        lines.append("")
    return "\n".join(lines)
