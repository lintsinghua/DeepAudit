"""
Tests for app/api/v1/endpoints/tasks.py

Covers:
- list_tasks: listing tasks, project filtering, empty results
- read_task: get single task, 404, 403 (wrong user)
- cancel_task: successful cancel, 404, 403, 400 (wrong status)
- read_task_issues: list issues, 404, 403
- update_issue: resolve issue, 404
- Markdown export: HTTP download, report contents, creator-only access
"""

import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import quote

import httpx
import pytest
from app.api import deps
from app.api.v1.endpoints.tasks import (
    IssueUpdateSchema,
    cancel_task,
    get_task_stats,
    list_tasks,
    read_task,
    read_task_issues,
    update_issue,
)
from app.db.base import Base
from app.db.session import get_db
from app.models.audit import AuditIssue, AuditTask
from app.models.project import Project
from app.models.user import User
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

USER_ID = "user-001"
OTHER_USER_ID = "user-002"
PROJECT_ID = "proj-001"
TASK_ID = "task-001"
ISSUES_URL = f"/api/v1/tasks/{TASK_ID}/issues"


def _make_user(user_id=USER_ID, is_active=True, is_superuser=False):
    user = MagicMock()
    user.id = user_id
    user.is_active = is_active
    user.is_superuser = is_superuser
    return user


def _make_task(
    task_id=TASK_ID,
    project_id=PROJECT_ID,
    created_by=USER_ID,
    status="completed",
    with_project=True,
):
    task = MagicMock()
    task.id = task_id
    task.project_id = project_id
    task.task_type = "repository"
    task.status = status
    task.branch_name = "main"
    task.exclude_patterns = "[]"
    task.scan_config = "{}"
    task.total_files = 10
    task.scanned_files = 10
    task.total_lines = 500
    task.issues_count = 3
    task.quality_score = 85.0
    task.started_at = datetime.now(UTC)
    task.completed_at = datetime.now(UTC)
    task.created_by = created_by
    task.created_at = datetime.now(UTC)
    if with_project:
        task.project = MagicMock()
        task.project.id = project_id
        task.project.name = "Test Project"
    else:
        task.project = None
    return task


def _make_issue(issue_id="issue-001", task_id=TASK_ID, status="open"):
    issue = MagicMock()
    issue.id = issue_id
    issue.task_id = task_id
    issue.file_path = "src/main.py"
    issue.line_number = 42
    issue.column_number = None
    issue.issue_type = "sql_injection"
    issue.severity = "high"
    issue.title = "SQL Injection"
    issue.message = "Potential SQL injection"
    issue.description = "Direct string interpolation in SQL query"
    issue.suggestion = "Use parameterized queries"
    issue.code_snippet = 'query = f"SELECT * FROM users WHERE id = {user_id}"'
    issue.ai_explanation = None
    issue.status = status
    issue.resolved_by = None
    issue.resolved_at = None
    issue.created_at = datetime.now(UTC)
    return issue


def _db_with_project_ids(project_ids):
    """Build db mock that returns project IDs from the first query."""
    db = AsyncMock()
    # First call: select(Project.id).where(owner_id == ...)
    proj_result = MagicMock()
    proj_result.fetchall.return_value = [(pid,) for pid in project_ids]
    return db


def _db_with_tasks(db, tasks):
    """Configure db.execute to return the given tasks on the second call."""
    task_result = MagicMock()
    scalars_mock = MagicMock()
    scalars_mock.all.return_value = tasks
    task_result.scalars.return_value = scalars_mock
    return task_result


def _db_with_scalar_first(db, obj):
    """Configure db.execute to return a single object via scalars().first()."""
    result = MagicMock()
    scalars = MagicMock()
    scalars.first.return_value = obj
    result.scalars.return_value = scalars
    return result


# ===================================================================
# list_tasks
# ===================================================================


class TestListTasks:
    @pytest.mark.asyncio
    async def test_list_tasks_returns_user_tasks(self):
        """Tasks belonging to the current user's projects are returned."""
        db = _db_with_project_ids([PROJECT_ID])
        task = _make_task()
        task_result = _db_with_tasks(db, [task])

        # First execute: project IDs; second: tasks
        proj_result = MagicMock()
        proj_result.fetchall.return_value = [(PROJECT_ID,)]
        db.execute.side_effect = [proj_result, task_result]

        user = _make_user()
        result = await list_tasks(db=db, current_user=user)

        assert len(result) == 1
        assert result[0].id == TASK_ID

    @pytest.mark.asyncio
    async def test_list_tasks_with_project_filter(self):
        """When project_id is provided, results are filtered."""
        db = _db_with_project_ids([PROJECT_ID, "proj-002"])
        task1 = _make_task(task_id="t1", project_id=PROJECT_ID)
        task2 = _make_task(task_id="t2", project_id="proj-002")
        task_result = _db_with_tasks(db, [task1])

        proj_result = MagicMock()
        proj_result.fetchall.return_value = [(task1.project_id, task2.project_id)]
        db.execute.side_effect = [proj_result, task_result]

        user = _make_user()
        result = await list_tasks(project_id=PROJECT_ID, db=db, current_user=user)

        # The function was called; we verify the filter was applied
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_list_tasks_no_projects_returns_empty(self):
        """When user has no projects, return an empty list."""
        db = AsyncMock()
        proj_result = MagicMock()
        proj_result.fetchall.return_value = []  # no projects

        # No project IDs means the query uses .where(False), returning nothing
        task_result = MagicMock()
        scalars_mock = MagicMock()
        scalars_mock.all.return_value = []
        task_result.scalars.return_value = scalars_mock

        db.execute.side_effect = [proj_result, task_result]

        user = _make_user()
        result = await list_tasks(db=db, current_user=user)

        assert result == []


# ===================================================================
# get_task_stats
# ===================================================================


@pytest.mark.asyncio
async def test_issue_counts_group_only_readable_tasks():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[
                    User.__table__,
                    Project.__table__,
                    AuditTask.__table__,
                    AuditIssue.__table__,
                ],
            )
        async with async_sessionmaker(engine)() as db:
            owner = User(id=USER_ID, email="owner@example.org", hashed_password="unused")
            other = User(id=OTHER_USER_ID, email="other@example.org", hashed_password="unused")
            db.add_all([owner, other])
            db.add_all(
                [
                    Project(id="mine", name="Mine", owner_id=USER_ID),
                    Project(id="other", name="Other", owner_id=OTHER_USER_ID),
                ]
            )
            for task_id, project, creator in [
                ("a", "mine", USER_ID),
                ("b", "mine", USER_ID),
                ("c", "mine", OTHER_USER_ID),
                ("d", "other", USER_ID),
            ]:
                db.add(
                    AuditTask(
                        id=task_id, project_id=project, created_by=creator, task_type="repository"
                    )
                )
            for task_id, issue_type in [
                ("a", "bug"),
                ("b", "bug"),
                ("a", "custom"),
                ("c", "private"),
                ("d", "private"),
            ]:
                db.add(
                    AuditIssue(
                        task_id=task_id, file_path="app.py", issue_type=issue_type, severity="low"
                    )
                )
            await db.flush()

            assert (await get_task_stats(db, owner)).issues_by_type == {"bug": 2, "custom": 1}
            assert (await get_task_stats(db, other)).issues_by_type == {}
    finally:
        await engine.dispose()


# ===================================================================
# read_task
# ===================================================================


class TestReadTask:
    @pytest.mark.asyncio
    async def test_read_task_success(self):
        """Returns task when it exists and belongs to current user."""
        task = _make_task()
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, task)

        user = _make_user()
        result = await read_task(id=TASK_ID, db=db, current_user=user)

        assert result.id == TASK_ID

    @pytest.mark.asyncio
    async def test_read_task_not_found(self):
        """Raises 404 when task does not exist."""
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, None)

        user = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            await read_task(id="nonexistent", db=db, current_user=user)
        assert exc_info.value.status_code == 404
        assert "任务不存在" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_read_task_wrong_user_forbidden(self):
        """Raises 403 when task belongs to another user."""
        task = _make_task(created_by=OTHER_USER_ID)
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, task)

        user = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            await read_task(id=TASK_ID, db=db, current_user=user)
        assert exc_info.value.status_code == 403
        assert "无权" in exc_info.value.detail


# ===================================================================
# cancel_task
# ===================================================================


class TestCancelTask:
    @pytest.mark.asyncio
    async def test_cancel_pending_task_success(self):
        """Successfully cancel a pending task."""
        task = _make_task(status="pending")
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, task)

        user = _make_user()
        with patch("app.api.v1.endpoints.tasks.task_control") as mock_tc:
            result = await cancel_task(id=TASK_ID, db=db, current_user=user)

        assert result["message"] == "任务已取消"
        assert result["task_id"] == TASK_ID
        assert task.status == "cancelled"
        mock_tc.cancel_task.assert_called_once_with(TASK_ID)

    @pytest.mark.asyncio
    async def test_cancel_running_task_success(self):
        """Successfully cancel a running task."""
        task = _make_task(status="running")
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, task)

        user = _make_user()
        with patch("app.api.v1.endpoints.tasks.task_control"):
            result = await cancel_task(id=TASK_ID, db=db, current_user=user)

        assert result["task_id"] == TASK_ID

    @pytest.mark.asyncio
    async def test_cancel_task_not_found(self):
        """Raises 404 when task does not exist."""
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, None)

        user = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            await cancel_task(id="nonexistent", db=db, current_user=user)
        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_cancel_task_wrong_user_forbidden(self):
        """Raises 403 when trying to cancel another user's task."""
        task = _make_task(created_by=OTHER_USER_ID, status="pending")
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, task)

        user = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            await cancel_task(id=TASK_ID, db=db, current_user=user)
        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_cancel_completed_task_raises_400(self):
        """Raises 400 when trying to cancel an already completed task."""
        task = _make_task(status="completed")
        db = AsyncMock()
        db.execute.return_value = _db_with_scalar_first(db, task)

        user = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            await cancel_task(id=TASK_ID, db=db, current_user=user)
        assert exc_info.value.status_code == 400
        assert "只能取消待处理或运行中的任务" in exc_info.value.detail


# ===================================================================
# read_task_issues
# ===================================================================


@pytest.fixture
async def issues_client(monkeypatch):
    from app.main import app

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[
                    User.__table__,
                    Project.__table__,
                    AuditTask.__table__,
                    AuditIssue.__table__,
                ],
            )
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            owner = User(id=USER_ID, email="owner@example.org", hashed_password="unused")
            other = User(id=OTHER_USER_ID, email="other@example.org", hashed_password="unused")
            db.add_all(
                [
                    owner,
                    other,
                    Project(id=PROJECT_ID, name="Project", owner_id=owner.id),
                    AuditTask(
                        id=TASK_ID,
                        project_id=PROJECT_ID,
                        created_by=owner.id,
                        task_type="repository",
                    ),
                    AuditTask(
                        id="other-task",
                        project_id=PROJECT_ID,
                        created_by=other.id,
                        task_type="repository",
                    ),
                    AuditIssue(
                        id="target",
                        task_id=TASK_ID,
                        severity="high",
                        issue_type="security",
                        status="suspicious",
                        title="Bounds check",
                        description="Threshold 75%",
                        file_path=r"src\rate_limit.py",
                        message="Legacy diagnostic",
                        created_at=datetime(2026, 1, 2),
                    ),
                    AuditIssue(
                        id="older",
                        task_id=TASK_ID,
                        severity="high",
                        issue_type="bug",
                        status="open",
                        file_path="src/rateXlimit.py",
                        created_at=datetime(2026, 1, 1),
                    ),
                    AuditIssue(
                        id="low",
                        task_id=TASK_ID,
                        severity="low",
                        issue_type="security",
                        status="confirmed",
                        title="Other bounds check",
                        file_path="src/low.py",
                    ),
                    AuditIssue(
                        id="foreign",
                        task_id="other-task",
                        severity="high",
                        issue_type="security",
                        status="suspicious",
                        title="Bounds check",
                        file_path="src/foreign.py",
                    ),
                ]
            )
            await db.commit()
            monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
            monkeypatch.setitem(app.dependency_overrides, deps.get_current_user, lambda: owner)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                yield client
    finally:
        await engine.dispose()


class TestReadTaskIssues:
    async def test_http_filters_and_original_order(self, issues_client):
        for params, expected in [
            ({}, ["low", "target", "older"]),
            ({"severity": "high"}, ["target", "older"]),
            ({"issue_type": "security"}, ["low", "target"]),
            ({"status": "suspicious"}, ["target"]),
            ({"search": "  bOuNds  "}, ["low", "target"]),
            (
                {
                    "severity": "high",
                    "issue_type": "security",
                    "status": "suspicious",
                    "search": "bounds",
                },
                ["target"],
            ),
            ({"severity": "low", "issue_type": "security", "status": "suspicious"}, []),
        ]:
            response = await issues_client.get(ISSUES_URL, params=params)
            assert response.status_code == 200
            assert [issue["id"] for issue in response.json()] == expected, params

    async def test_http_search_matches_literal_text_across_fields(self, issues_client):
        for term in ("THRESHOLD", "RATE_LIMIT.PY", "legacy DIAGnostic", "%", "_", "\\"):
            response = await issues_client.get(ISSUES_URL, params={"search": term})
            assert response.status_code == 200
            assert [issue["id"] for issue in response.json()] == ["target"], term

    async def test_filters_and_triage_respect_task_ownership(self, issues_client):
        other_url = "/api/v1/tasks/other-task/issues"
        assert (await issues_client.get(other_url, params={"search": "bounds"})).status_code == 403
        for url in (f"{other_url}/foreign", f"{ISSUES_URL}/foreign"):
            assert (await issues_client.patch(url, json={"status": "confirmed"})).status_code == 404

    @pytest.mark.asyncio
    async def test_read_issues_success(self):
        """Returns issues for a task owned by the current user."""
        task = _make_task(with_project=False)
        issue1 = _make_issue(issue_id="i1")
        issue2 = _make_issue(issue_id="i2")

        db = AsyncMock()

        # First execute: fetch task
        task_result = _db_with_scalar_first(db, task)
        # Second execute: fetch issues
        issue_result = MagicMock()
        issue_scalars = MagicMock()
        issue_scalars.all.return_value = [issue1, issue2]
        issue_result.scalars.return_value = issue_scalars

        db.execute.side_effect = [task_result, issue_result]

        user = _make_user()
        result = await read_task_issues(id=TASK_ID, db=db, current_user=user)

        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_read_issues_task_not_found(self):
        """Raises 404 when task does not exist."""
        db = AsyncMock()

        task_result = _db_with_scalar_first(db, None)
        db.execute.return_value = task_result

        user = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            await read_task_issues(id="nonexistent", db=db, current_user=user)
        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_read_issues_wrong_user_forbidden(self):
        """Raises 403 when task belongs to another user."""
        task = _make_task(created_by=OTHER_USER_ID, with_project=False)
        db = AsyncMock()

        task_result = _db_with_scalar_first(db, task)
        db.execute.return_value = task_result

        user = _make_user()
        with pytest.raises(HTTPException) as exc_info:
            await read_task_issues(id=TASK_ID, db=db, current_user=user)
        assert exc_info.value.status_code == 403


# ===================================================================
# update_issue
# ===================================================================


class TestUpdateIssue:
    async def test_http_triage_statuses(self, issues_client):
        url = f"{ISSUES_URL}/older"
        for status in ("confirmed", "suspicious", "false_positive", "resolved", "open"):
            response = await issues_client.patch(url, json={"status": status})
            assert response.status_code == 200
            assert response.json()["status"] == status
            matching = await issues_client.get(
                ISSUES_URL, params={"status": status, "issue_type": "bug"}
            )
            assert [issue["id"] for issue in matching.json()] == ["older"]

        assert (await issues_client.patch(url, json={"status": "unknown"})).status_code == 422
        matching = await issues_client.get(ISSUES_URL, params={"status": "open"})
        assert [issue["id"] for issue in matching.json()] == ["older"]

    @pytest.mark.asyncio
    async def test_resolve_issue_success(self):
        """Resolve an issue and set resolved_by/resolved_at."""
        issue = _make_issue(status="open")
        db = AsyncMock()

        issue_result = MagicMock()
        issue_scalars = MagicMock()
        issue_scalars.first.return_value = issue
        issue_result.scalars.return_value = issue_scalars
        db.execute.return_value = issue_result

        user = _make_user()
        update = IssueUpdateSchema(status="resolved")
        await update_issue(
            task_id=TASK_ID, issue_id="issue-001", issue_update=update, db=db, current_user=user
        )

        assert issue.status == "resolved"
        assert issue.resolved_by == USER_ID
        assert issue.resolved_at is not None

    @pytest.mark.asyncio
    async def test_update_issue_not_found(self):
        """Raises 404 when issue does not exist."""
        db = AsyncMock()

        issue_result = MagicMock()
        issue_scalars = MagicMock()
        issue_scalars.first.return_value = None
        issue_result.scalars.return_value = issue_scalars
        db.execute.return_value = issue_result

        user = _make_user()
        update = IssueUpdateSchema(status="resolved")
        with pytest.raises(HTTPException) as exc_info:
            await update_issue(
                task_id=TASK_ID,
                issue_id="nonexistent",
                issue_update=update,
                db=db,
                current_user=user,
            )
        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_update_issue_status_false_positive(self):
        """Update issue status to false_positive (not resolved, so no resolved_by)."""
        issue = _make_issue(status="open")
        db = AsyncMock()

        issue_result = MagicMock()
        issue_scalars = MagicMock()
        issue_scalars.first.return_value = issue
        issue_result.scalars.return_value = issue_scalars
        db.execute.return_value = issue_result

        user = _make_user()
        update = IssueUpdateSchema(status="false_positive")
        await update_issue(
            task_id=TASK_ID, issue_id="issue-001", issue_update=update, db=db, current_user=user
        )

        assert issue.status == "false_positive"
        # resolved_by should NOT be set since status is not "resolved"
        assert issue.resolved_by is None


REPORT_TASK_ID = "12345678-scan"


@pytest.fixture
async def task_report_client(monkeypatch):
    from app.main import app

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[
                    User.__table__,
                    Project.__table__,
                    AuditTask.__table__,
                    AuditIssue.__table__,
                ],
            )
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            owner = User(id=USER_ID, email="owner@example.org", hashed_password="unused")
            db.add_all(
                [
                    owner,
                    User(id=OTHER_USER_ID, email="other@example.org", hashed_password="unused"),
                    Project(id=PROJECT_ID, name="审计示例", owner_id=USER_ID),
                ]
            )
            db.add_all(
                [
                    AuditTask(
                        id=REPORT_TASK_ID,
                        project_id=PROJECT_ID,
                        created_by=USER_ID,
                        task_type="repository",
                        status="completed",
                        branch_name="feature/reports",
                        quality_score=83.5,
                        scanned_files=7,
                        total_files=9,
                        total_lines=234,
                        issues_count=99,
                    ),
                    AuditTask(
                        id="空#task",
                        project_id=PROJECT_ID,
                        created_by=USER_ID,
                        task_type="repository",
                    ),
                    AuditTask(
                        id="private",
                        project_id=PROJECT_ID,
                        created_by=OTHER_USER_ID,
                        task_type="repository",
                    ),
                ]
            )
            db.add_all(
                [
                    AuditIssue(
                        task_id=REPORT_TASK_ID,
                        file_path="style.py",
                        severity="low",
                        issue_type="style",
                        message="Legacy title",
                        status="false_positive",
                    ),
                    AuditIssue(
                        task_id=REPORT_TASK_ID,
                        file_path="module.py",
                        severity="medium",
                        issue_type="bug",
                        title="Missing return",
                        message="Repository scan description",
                        column_number=5,
                        ai_explanation="An earlier exit can skip the return.",
                    ),
                    AuditIssue(
                        task_id=REPORT_TASK_ID,
                        file_path="cache.py",
                        severity="high",
                        issue_type="performance",
                        title="Cache miss",
                        line_number=8,
                    ),
                    AuditIssue(
                        task_id=REPORT_TASK_ID,
                        file_path="config.py",
                        severity="medium",
                        issue_type="bug",
                        title="Misconfigured retry",
                        created_at=datetime(2000, 1, 1, tzinfo=UTC),
                        code_snippet='password: str = "fixture password"\nurl = "https://user:fixture-auth@example.invalid"',
                    ),
                    AuditIssue(
                        task_id=REPORT_TASK_ID,
                        file_path="docs/`sample`.md",
                        severity="critical",
                        issue_type="security",
                        title="Exposed credential",
                        line_number=12,
                        column_number=4,
                        description="Quoted ![image](https://example.invalid/image) in a document.",
                        code_snippet='  API_KEY = "fixture-code-secret"\n```\n# literal code\n````\n  end()\n',
                        suggestion="Load the credential at runtime.",
                        status="resolved",
                        ai_explanation=json.dumps(
                            {
                                "what": "发现明文凭据",
                                "why": "Bearer fixture-ai-secret",
                                "how": "Remove ghp_fixtureToken from source.",
                            }
                        ),
                    ),
                    AuditIssue(
                        task_id="private",
                        file_path="private.txt",
                        severity="critical",
                        issue_type="security",
                        title="Other task's issue",
                    ),
                ]
            )
            await db.commit()
            monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
            monkeypatch.setitem(app.dependency_overrides, deps.get_current_user, lambda: owner)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://test"
            ) as client:
                yield client
    finally:
        await engine.dispose()


async def test_markdown_report_download(task_report_client):
    response = await task_report_client.get(f"/api/v1/tasks/{REPORT_TASK_ID}/report/markdown")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/markdown; charset=utf-8"
    assert (
        response.headers["content-disposition"] == 'attachment; filename="audit-report-12345678.md"'
    )
    md = response.content.decode("utf-8")

    for value in (
        "# DeepAudit 逐文件扫描报告",
        "审计示例",
        REPORT_TASK_ID,
        "feature/reports",
        "completed",
        "83.5/100",
        "7/9",
        "234",
        "问题汇总（5）",
    ):
        assert value in md
    timestamp = re.search(r"\*\*导出时间 \(UTC\)\*\*: (.+)", md).group(1)
    assert datetime.fromisoformat(timestamp).tzinfo == UTC
    for category in ("critical", "high", "low", "security", "performance", "style"):
        assert f"| {category} | 1 |" in md
    assert "| medium | 2 |" in md
    assert "| bug | 2 |" in md
    assert "| maintainability | 0 |" in md
    assert re.findall(r"^### (.+)$", md, re.M) == [
        "1. [CRITICAL] Exposed credential",
        "2. [HIGH] Cache miss",
        "3. [MEDIUM] Missing return",
        "4. [MEDIUM] Misconfigured retry",
        "5. [LOW] Legacy title",
    ]
    for value in (
        "resolved",
        "false_positive",
        "docs/`sample`.md:12:4",
        "cache.py:8",
        "module.py (列 5)",
        "Repository scan description",
        "Load the credential at runtime.",
        "发现明文凭据",
        "An earlier exit can skip the return.",
    ):
        assert value in md
    assert "\n`````\n  API_KEY = [REDACTED]\n```\n# literal code\n````\n  end()\n`````\n" in md
    for private in (
        "fixture-code-secret",
        "fixture-ai-secret",
        "ghp_fixtureToken",
        "fixture password",
        "fixture-auth",
        "Other task's issue",
    ):
        assert private not in md
    assert "![image](" not in md


async def test_markdown_report_empty_task(task_report_client):
    response = await task_report_client.get(f"/api/v1/tasks/{quote('空#task')}/report/markdown")
    assert response.status_code == 200
    assert (
        response.headers["content-disposition"]
        == "attachment; filename*=UTF-8''audit-report-%E7%A9%BA%23task.md"
    )
    assert "| critical | 0 |" in response.text
    assert "| security | 0 |" in response.text
    assert "暂无问题记录" in response.text
    assert "### " not in response.text


@pytest.mark.parametrize(("task_id", "status"), [("private", 403), ("missing", 404)])
async def test_markdown_report_access(task_report_client, task_id, status):
    response = await task_report_client.get(f"/api/v1/tasks/{task_id}/report/markdown")
    assert response.status_code == status
    assert "Content-Disposition" not in response.headers


def test_markdown_report_without_weasyprint():
    # A fresh interpreter also catches eager imports on machines that can render PDFs.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
sys.modules["weasyprint"] = None
from app.services.report_generator import ReportGenerator
assert "standalone-task" in ReportGenerator.generate_task_markdown_report({"id": "standalone-task"}, [])
""",
        ],
        check=True,
    )
