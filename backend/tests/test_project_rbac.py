"""Exercise project roles at the HTTP boundary and again when queued work starts."""

import io
import json
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile

import pytest
from sqlalchemy import delete, event, select, update

# isort: split
from app.api.v1.endpoints import agent_tasks, projects, scan, tasks
from app.core.permissions import (
    ProjectPermission,
    compute_project_capabilities,
    user_has_project_permission_by_id,
)
from app.core.security import create_access_token
from app.models import (
    AgentCheckpoint,
    AgentFinding,
    AgentTask,
    AuditIssue,
    AuditTask,
    Project,
    ProjectMember,
    User,
    UserConfig,
)
from app.services import scanner, zip_storage
from app.services.audit_engine import persistence
from app.utils import repo_utils

ROLES = ("owner", "admin", "member", "viewer", "system_admin", "outsider")
DELETE = {"owner", "system_admin"}
MANAGE = DELETE | {"admin"}
SCAN = MANAGE | {"member"}
VIEW = SCAN | {"viewer"}


def _capabilities(role):
    return {
        "can_view": role in VIEW,
        "can_scan": role in SCAN,
        "can_triage": role in SCAN,
        "can_manage_source": role in MANAGE,
        "can_manage_tasks": role in MANAGE,
        "can_edit": role in MANAGE,
        "can_manage_members": role in MANAGE,
        "can_delete": role in DELETE,
    }


def _assert_access(response, allowed):
    assert response.status_code == (200 if allowed else 403), (
        response.request.method,
        response.request.url,
        response.text[:500],
    )


def _login(client, who):
    client.headers["Authorization"] = f"Bearer {create_access_token(who)}"


def _zip():
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("main.py", "pass")
    return data.getvalue()


@pytest.fixture
async def team(rbac_sessions, tmp_path, monkeypatch):
    monkeypatch.setattr(agent_tasks, "async_session_factory", rbac_sessions)
    async with rbac_sessions() as db:
        db.add_all(
            [
                Project(
                    id="repo",
                    owner_id="owner",
                    name="Repo",
                    repository_type="github",
                    repository_url="https://github.com/example/repo",
                ),
                Project(id="zip", owner_id="owner", name="ZIP", source_type="zip"),
                Project(id="deleted", owner_id="owner", name="Deleted", is_active=False),
                Project(id="private", owner_id="system_admin", name="Private"),
                Project(id="trash", owner_id="system_admin", name="Trash", is_active=False),
            ]
        )
        await db.flush()
        for project_id in ("repo", "zip", "deleted"):
            for role in ("admin", "member", "viewer"):
                db.add(
                    ProjectMember(
                        id=f"{project_id}-{role}", project_id=project_id, user_id=role, role=role
                    )
                )
        db.add(ProjectMember(project_id="zip", user_id="system_admin", role="viewer"))
        await db.commit()
    archive = tmp_path / "source.zip"
    archive.write_bytes(_zip())
    await zip_storage.save_project_zip("zip", str(archive), archive.name, owner_id="owner")


@pytest.fixture(params=ROLES)
def actor(request, team, rbac_client):
    _login(rbac_client, request.param)
    return request.param


async def test_projects_scopes_counts_and_capabilities(actor, rbac_client, rbac_sessions):
    async with rbac_sessions() as db:
        db.add(ProjectMember(project_id="repo", user_id="member", role="member"))
        await db.commit()
    expected = {"repo", "zip"} if actor in VIEW else set()
    deleted = {"deleted"} if actor in DELETE else set()
    if actor == "system_admin":
        expected.add("private")
        deleted.add("trash")
    assert compute_project_capabilities(actor) == _capabilities(actor)
    for scope in ("all", "mine"):
        ids = {"private", "zip"} if actor == "system_admin" and scope == "mine" else expected
        response = await rbac_client.get("/projects/", params={"scope": scope})
        _assert_access(response, True)
        assert int(response.headers["X-Total-Count"]) == len(ids) == len(response.json())
        assert {p["id"] for p in response.json()} == ids
        for item in response.json():
            role = "owner" if item["id"] == "private" else actor
            assert item["current_user_role"] == role
            assert item["capabilities"] == _capabilities(role)
        stats = (await rbac_client.get("/projects/stats", params={"scope": scope})).json()
        assert stats["active_projects"] == len(ids)
        total = len(ids) + int(actor in VIEW and not (actor == "system_admin" and scope == "mine"))
        assert stats["total_projects"] == total + int(actor == "system_admin")

    recycle = (await rbac_client.get("/projects/deleted")).json()
    assert {item["id"] for item in recycle} == deleted
    for item in recycle:
        assert item["current_user_role"] == (
            "owner" if item["owner_id"] == actor else "system_admin"
        )
        assert item["capabilities"] == _capabilities("owner")
    included = await rbac_client.get("/projects/?include_deleted=true")
    assert {item["id"] for item in included.json()} == expected | deleted

    response = await rbac_client.get("/projects/repo")
    _assert_access(response, actor in VIEW)
    if actor in VIEW:
        assert response.json()["current_user_role"] == actor
        assert response.json()["capabilities"] == _capabilities(actor)
    changed = await rbac_client.put("/projects/repo", json={"name": "Edited"})
    _assert_access(changed, actor in MANAGE)
    if actor in MANAGE:
        assert changed.json()["current_user_role"] == actor
        assert changed.json()["capabilities"] == _capabilities(actor)
        assert changed.json()["owner"]["id"] == "owner"
    new = await rbac_client.post("/projects/", json={"name": "new", "source_type": "zip"})
    assert new.json()["current_user_role"] == "owner"
    assert new.json()["capabilities"] == _capabilities("owner")


async def test_pagination_batches_memberships_and_denies_invalid_legacy_roles(
    team, rbac_sessions, rbac_client
):
    async with rbac_sessions() as db:
        db.add_all(
            [
                ProjectMember(project_id="private", user_id="member", role="owner"),
                ProjectMember(project_id="repo", user_id="member", role="member"),
            ]
        )
        await db.commit()
    _login(rbac_client, "member")
    statements = []

    @event.listens_for(rbac_sessions.kw["bind"].sync_engine, "before_cursor_execute")
    def collect(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT project_members."):
            statements.append(statement)

    response = await rbac_client.get("/projects/")
    assert len(statements) == 1
    assert response.headers["X-Total-Count"] == "2"
    pages = [await rbac_client.get(f"/projects/?limit=1&skip={i}") for i in range(3)]
    assert [p.json() for p in pages] == [response.json()[:1], response.json()[1:], []]
    assert all(p.headers["X-Total-Count"] == "2" for p in pages)
    assert (await rbac_client.get("/projects/private")).status_code == 403
    assert (await rbac_client.get("/projects/missing")).status_code == 404
    assert (await rbac_client.get("/projects/?scope=unknown")).status_code == 422


async def test_delete_restore_permanent_only_for_owner_and_system_admin(actor, rbac_client):
    _assert_access(await rbac_client.delete("/projects/repo"), actor in DELETE)
    _assert_access(await rbac_client.post("/projects/repo/restore"), actor in DELETE)
    _assert_access(await rbac_client.delete("/projects/deleted/permanent"), actor in DELETE)
    _login(rbac_client, "owner")
    assert (await rbac_client.get("/projects/repo")).json()["is_active"]
    recycle = (await rbac_client.get("/projects/deleted")).json()
    assert [item["id"] for item in recycle] == ([] if actor in DELETE else ["deleted"])


async def test_project_source_and_scan_permissions(
    actor, rbac_client, rbac_sessions, monkeypatch, public_git_dns
):
    monkeypatch.setattr(repo_utils.settings, "GITHUB_TOKEN", "operator")
    branches = AsyncMock(return_value=["main"])
    listing = AsyncMock(return_value=[{"path": "file.py"}])
    repo_worker = AsyncMock()
    zip_worker = AsyncMock()
    monkeypatch.setattr(projects, "get_github_branches", branches)
    monkeypatch.setattr(projects, "get_github_files", listing)
    monkeypatch.setattr(projects, "scan_repo_task", repo_worker)
    monkeypatch.setattr(scan, "process_zip_task", zip_worker)

    for path in ("repo/branches", "repo/files", "zip/files", "zip/zip"):
        result = await rbac_client.get(f"/projects/{path}")
        _assert_access(result, actor in VIEW)
        if actor in VIEW and path == "zip/zip":
            assert result.json()["original_filename"] == "source.zip"
        if actor in VIEW and path == "zip/files":
            assert result.json() == [{"path": "main.py", "size": 4}]
    if actor in VIEW:
        expected = "operator" if actor == "system_admin" else None
        assert branches.await_args.args[1] == listing.await_args.args[2] == expected
    else:
        branches.assert_not_called()
        listing.assert_not_called()

    started = await rbac_client.post("/projects/repo/scan")
    _assert_access(started, actor in SCAN)
    assert repo_worker.await_count == int(actor in SCAN)
    stored = await rbac_client.post("/scan/scan-stored-zip?project_id=zip")
    _assert_access(stored, actor in SCAN)
    assert zip_worker.await_count == int(actor in SCAN)
    file = {"file": ("replacement.zip", _zip(), "application/zip")}
    _assert_access(await rbac_client.post("/projects/zip/zip", files=file), actor in MANAGE)
    upload = await rbac_client.post("/scan/upload-zip", data={"project_id": "zip"}, files=file)
    _assert_access(upload, actor in MANAGE)
    assert zip_worker.await_count == int(actor in SCAN) + int(actor in MANAGE)
    meta = await zip_storage.get_project_zip_meta("zip", "owner")
    assert meta["original_filename"] == ("replacement.zip" if actor in MANAGE else "source.zip")
    assert meta["owner_id"] == "owner"
    _assert_access(await rbac_client.delete("/projects/zip/zip"), actor in MANAGE)
    assert await zip_storage.has_project_zip("zip", "owner") == (actor not in MANAGE)
    async with rbac_sessions() as db:
        creators = (await db.scalars(select(AuditTask.created_by))).all()
        assert creators == [actor] * (repo_worker.await_count + zip_worker.await_count)


async def test_member_permissions_and_candidates(actor, rbac_client):
    base = "/projects/repo"
    _assert_access(await rbac_client.get(base + "/members"), actor in VIEW)
    candidates = await rbac_client.get(base + "/member-candidates?q=example")
    _assert_access(candidates, actor in MANAGE)
    if actor in MANAGE:
        rows = candidates.json()
        assert {row["id"] for row in rows} == {"outsider", "system_admin"}
        assert all(set(row) == {"id", "email", "full_name", "avatar_url"} for row in rows)
    added = await rbac_client.post(
        base + "/members", json={"email": "OUTSIDER@example.org", "role": "viewer"}
    )
    _assert_access(added, actor in MANAGE)
    member_id = added.json()["id"] if actor in MANAGE else "repo-viewer"
    url = base + "/members/" + member_id
    edited = await rbac_client.put(url, json={"role": "member"})
    _assert_access(edited, actor in MANAGE)
    if actor in MANAGE:
        assert added.json()["role"] == "viewer" and edited.json()["role"] == "member"
        assert edited.json()["user"]["id"] == "outsider"
    _assert_access(await rbac_client.delete(url), actor in MANAGE)


async def test_member_validation_search_and_project_admin_boundaries(
    team, rbac_client, rbac_sessions
):
    base = "/projects/repo/members"
    candidates = "/projects/repo/member-candidates"
    _login(rbac_client, "owner")
    async with rbac_sessions() as db:
        await db.execute(update(User).where(User.id == "outsider").values(full_name=r"QA%_\Team"))
        await db.commit()
    for query in ("a%", "%_", "_\\", r"\T"):
        response = await rbac_client.get(candidates, params={"q": query})
        assert [item["id"] for item in response.json()] == ["outsider"]
    for params in ({"q": "a"}, {"q": "q" * 101}, {"q": "ab", "limit": 21}, {"q": "ab", "limit": 0}):
        assert (await rbac_client.get(candidates, params=params)).status_code == 422
    for body, status in [
        ({}, 400),
        ({"user_id": "owner"}, 400),
        ({"email": "inactive@example.org"}, 400),
        ({"user_id": "viewer"}, 400),
        ({"user_id": "absent"}, 404),
        ({"user_id": "outsider", "role": "owner"}, 422),
    ]:
        assert (await rbac_client.post(base, json=body)).status_code == status
    assert (await rbac_client.put(base + "/repo-member", json={"role": "root"})).status_code == 422
    _login(rbac_client, "admin")
    assert (
        await rbac_client.post(base, json={"user_id": "outsider", "role": "admin"})
    ).status_code == 403
    _login(rbac_client, "owner")
    second = await rbac_client.post(base, json={"user_id": "outsider", "role": "admin"})
    assert second.json()["role"] == "admin"
    assert second.json()["user_id"] == "outsider"
    other_admin = base + "/" + second.json()["id"]
    _login(rbac_client, "admin")
    for path, role in [
        (other_admin, "viewer"),
        (base + "/repo-admin", "member"),
        (base + "/repo-member", "admin"),
    ]:
        assert (await rbac_client.put(path, json={"role": role})).status_code == 403
    assert (await rbac_client.delete(other_admin)).status_code == 403
    assert (await rbac_client.delete(base + "/zip-viewer")).status_code == 404
    assert (await rbac_client.delete(base + "/repo-admin")).is_success
    assert (await rbac_client.get(base)).status_code == 403
    _login(rbac_client, "system_admin")
    assert (await rbac_client.put(other_admin, json={"role": "member"})).is_success
    assert (await rbac_client.delete(other_admin)).is_success


@pytest.fixture
async def work(team, rbac_sessions):
    async with rbac_sessions() as db:
        for creator in ("owner", "member", "viewer", "system_admin"):
            project_id = "private" if creator == "system_admin" else "repo"
            db.add(
                AuditTask(
                    id=creator,
                    project_id=project_id,
                    created_by=creator,
                    status="pending",
                    task_type="repository",
                )
            )
            db.add(
                AgentTask(
                    id=creator,
                    project_id=project_id,
                    created_by=creator,
                    status="pending",
                    engine_version="v2",
                )
            )
        db.add_all(
            [
                AgentTask(id="done", project_id="repo", created_by="owner", status="completed"),
                AgentTask(id="paused", project_id="repo", created_by="owner", status="paused"),
            ]
        )
        await db.flush()
        for creator in ("owner", "member", "system_admin"):
            db.add(
                AuditIssue(
                    id=creator,
                    task_id=creator,
                    file_path="main.py",
                    severity="high",
                    issue_type="private" if creator == "system_admin" else "bug",
                )
            )
        db.add(
            AgentFinding(
                id="finding",
                task_id="done",
                vulnerability_type="test",
                severity="medium",
                title="Example",
            )
        )
        db.add(
            AgentCheckpoint(
                id="checkpoint",
                task_id="done",
                agent_id="agent",
                agent_name="Agent",
                agent_type="task",
                status="completed",
                state_data="{}",
            )
        )
        await db.commit()


async def test_task_list_and_statistics_follow_projects(actor, work, rbac_client):
    visible = {"owner", "member", "viewer"} if actor in VIEW else set()
    for scope in ("all", "mine"):
        expected = visible
        if actor == "system_admin":
            expected = {"system_admin"} if scope == "mine" else visible | {"system_admin"}
        for path in ("/tasks/", "/agent-tasks/"):
            ids = set(expected)
            if path == "/agent-tasks/" and "owner" in ids:
                ids.update(("paused", "done"))
            response = await rbac_client.get(path, params={"scope": scope})
            assert len(response.json()) == len(ids)
            assert {task["id"] for task in response.json()} == ids
            filtered = await rbac_client.get(path, params={"scope": scope, "project_id": "private"})
            assert [task["id"] for task in filtered.json()] == (
                ["system_admin"] if actor == "system_admin" else []
            )
        stats = (await rbac_client.get("/projects/stats", params={"scope": scope})).json()
        assert stats["total_tasks"] == (8 if "owner" in expected else 0) + (
            2 if "system_admin" in expected else 0
        )
        assert stats["total_issues"] == (3 if "owner" in expected else 0) + (
            1 if "system_admin" in expected else 0
        )
    issues = {"bug": 2} if actor in VIEW else {}
    if actor == "system_admin":
        issues["private"] = 1
    assert (await rbac_client.get("/tasks/stats")).json()["issues_by_type"] == issues


async def test_combined_statistics_count_scores_and_resolutions_only_in_scope(
    work, rbac_sessions, rbac_client
):
    async with rbac_sessions() as db:
        await db.execute(
            update(AuditTask)
            .where(AuditTask.id == "owner")
            .values(status="completed", quality_score=80)
        )
        await db.execute(
            update(AuditTask)
            .where(AuditTask.id == "member")
            .values(status="completed", quality_score=0)
        )
        await db.execute(
            update(AuditTask)
            .where(AuditTask.id == "system_admin")
            .values(status="completed", quality_score=100)
        )
        await db.execute(update(AgentTask).where(AgentTask.id == "done").values(quality_score=60))
        await db.execute(update(AgentTask).where(AgentTask.id == "paused").values(quality_score=50))
        await db.execute(
            update(AuditIssue).where(AuditIssue.id == "owner").values(status="resolved")
        )
        await db.execute(update(AgentFinding).values(status="fixed"))
        await db.commit()
    for actor, count, average in (("member", 3, 70), ("system_admin", 4, 80)):
        _login(rbac_client, actor)
        stats = (await rbac_client.get("/projects/stats")).json()
        assert stats["resolved_issues"] == 2
        assert stats["completed_tasks"] == count
        assert stats["avg_quality_score"] == average


async def test_task_read_triage_report_and_cancel(
    actor, work, rbac_client, monkeypatch, rbac_sessions
):
    render = Mock(return_value=b"pdf")
    monkeypatch.setattr(tasks.ReportGenerator, "generate_task_report", render)
    for who in ("owner", "member"):
        for suffix in ("", "/issues", "/report/markdown", "/report/pdf"):
            response = await rbac_client.get(f"/tasks/{who}{suffix}")
            _assert_access(response, actor in VIEW)
            if actor in VIEW and suffix == "/issues":
                assert [entry["id"] for entry in response.json()] == [who]
    assert render.call_count == (2 if actor in VIEW else 0)
    response = await rbac_client.patch("/tasks/owner/issues/owner", json={"status": "resolved"})
    _assert_access(response, actor in SCAN)
    if actor in SCAN:
        assert response.json()["resolved_by"] == actor
    mismatch = await rbac_client.patch("/tasks/owner/issues/member", json={"status": "resolved"})
    assert mismatch.status_code == 404
    for creator in ("owner", "member", "viewer"):
        allowed = actor in MANAGE or (creator == actor and actor in SCAN)
        _assert_access(await rbac_client.post(f"/tasks/{creator}/cancel"), allowed)
        async with rbac_sessions() as db:
            task = await db.get(AuditTask, creator)
            assert task.status == ("cancelled" if allowed else "pending")


async def test_agent_read_endpoints_and_triage(actor, work, rbac_client):
    for suffix in (
        "",
        "/findings",
        "/findings/finding",
        "/slices",
        "/signals",
        "/blackboard",
        "/tree",
        "/agent-tree",
        "/events/list",
        "/events/export",
        "/events",
        "/stream",
        "/summary",
        "/checkpoints",
        "/checkpoints/checkpoint",
        "/report",
        "/export?format=json",
    ):
        response = await rbac_client.get("/agent-tasks/done" + suffix)
        _assert_access(response, actor in VIEW)
        if actor in VIEW and suffix in ("/events", "/stream"):
            assert "event: task_end" in response.text
        if actor in VIEW and suffix == "/findings":
            assert response.json()[0]["title"] == "Example"
    response = await rbac_client.patch(
        "/agent-tasks/done/findings/finding", json={"status": "confirmed"}
    )
    _assert_access(response, actor in SCAN)
    if actor in SCAN:
        assert response.json()["is_verified"]
        wrong = await rbac_client.patch(
            "/agent-tasks/member/findings/finding", json={"status": "fixed"}
        )
        assert wrong.status_code == 404


async def test_agent_create_start_resume_cancel_delete(
    actor, work, rbac_client, rbac_sessions, monkeypatch
):
    launch = AsyncMock()
    monkeypatch.setattr(agent_tasks, "_execute_agent_task", launch)
    created = await rbac_client.post("/agent-tasks/", json={"project_id": "repo"})
    _assert_access(created, actor in SCAN)
    start = await rbac_client.post("/agent-tasks/owner/start")
    _assert_access(start, actor in SCAN)
    resumed = await rbac_client.post("/agent-tasks/paused/resume")
    _assert_access(resumed, actor in SCAN)
    if actor in SCAN:
        assert created.json()["created_by"] == actor
        assert [call.args[0] for call in launch.await_args_list] == [
            created.json()["id"],
            "owner",
            "paused",
        ]
        assert launch.await_args.kwargs["resume"] is True
        async with rbac_sessions() as db:
            assert (await db.get(AgentTask, created.json()["id"])).created_by == actor
    else:
        launch.assert_not_called()
    for creator in ("owner", "member", "viewer"):
        url = "/agent-tasks/" + creator
        allowed = actor in MANAGE or (actor == creator and actor in SCAN)
        _assert_access(await rbac_client.post(url + "/cancel"), allowed)
        async with rbac_sessions() as db:
            assert (await db.get(AgentTask, creator)).status == (
                "cancelled" if allowed else "pending"
            )
        _assert_access(await rbac_client.delete(url), allowed)
        async with rbac_sessions() as db:
            assert (await db.get(AgentTask, creator) is None) == allowed


@pytest.mark.parametrize("change", ["unchanged", "removed", "viewer", "disabled", "invalid"])
async def test_queued_work_rechecks_creator_before_accessing_source(
    change, team, rbac_sessions, monkeypatch, public_git_dns, tmp_path
):
    from fastapi import BackgroundTasks

    monkeypatch.setattr(projects, "AsyncSessionLocal", rbac_sessions)
    monkeypatch.setattr(scan, "AsyncSessionLocal", rbac_sessions)
    monkeypatch.setattr(repo_utils.settings, "GITHUB_TOKEN", "operator")
    monkeypatch.setattr(repo_utils.settings, "GITLAB_TOKEN", "operator")
    # Use a real queue and real DB sessions. Pause between scheduling and starting each worker.
    queue = BackgroundTasks()
    async with rbac_sessions() as db:
        creator = await db.get(User, "member")
        creator.is_superuser = True  # A stale compatibility flag must not expose operator tokens.
        db.add(UserConfig(user_id="member", other_config='{"gitlabToken":"personal"}'))
        await db.commit()
        zipped = await scan.scan_stored_zip("zip", queue, db=db, current_user=creator)
        repo = await projects.scan_project("repo", queue, db=db, current_user=creator)
        agent = await agent_tasks.create_agent_task(
            agent_tasks.AgentTaskCreate(project_id="repo"), queue, db, creator
        )
        assert len(queue.tasks) == 3
        if change == "removed":
            await db.execute(delete(ProjectMember).where(ProjectMember.user_id == "member"))
        if change in ("viewer", "invalid"):
            await db.execute(
                update(ProjectMember).where(ProjectMember.user_id == "member").values(role=change)
            )
        if change == "disabled":
            creator.is_active = False
        await db.commit()

    read_zip = AsyncMock(wraps=scan.load_project_zip)
    listing = AsyncMock(return_value=[{"path": "file.py", "url": "file"}])
    fetch = AsyncMock(return_value="pass")
    service = AsyncMock()
    service.analyze_code.return_value = {"issues": [], "quality_score": 90}
    loader = AsyncMock(return_value=(str(tmp_path), "a" * 64))
    audit = AsyncMock()
    monkeypatch.setattr(scan, "load_project_zip", read_zip)
    monkeypatch.setattr(scanner, "get_github_files", listing)
    monkeypatch.setattr(scanner, "fetch_file_content", fetch)
    monkeypatch.setattr(scan, "LLMService", lambda **kwargs: service)
    monkeypatch.setattr(scanner, "LLMService", lambda **kwargs: service)
    monkeypatch.setattr(agent_tasks, "_get_project_root", loader)
    monkeypatch.setattr(persistence, "run_standalone_audit", audit)
    await queue()

    async with rbac_sessions() as db:
        zip_row = await db.get(AuditTask, zipped["task_id"])
        repo_row = await db.get(AuditTask, repo["task_id"])
        agent_row = await db.get(AgentTask, agent.id)
        if change == "unchanged":
            read_zip.assert_awaited_once_with("zip", owner_id="owner")
            assert zip_row.status == repo_row.status == "completed"
            assert service.analyze_code.await_count == 2
            assert listing.await_args.args[2] is None
            fetch.assert_awaited_once_with("file", {})
            loader.assert_awaited_once()
            assert loader.await_args.kwargs["github_token"] is None
            assert loader.await_args.kwargs["gitlab_token"] == "personal"
            audit.assert_awaited_once()
        else:
            assert zip_row.status == repo_row.status == agent_row.status == "failed"
            assert json.loads(zip_row.scan_config)["failure"] == "无权读取此项目的 ZIP 文件"
            assert json.loads(repo_row.scan_config)["failure"] == "无权扫描此项目"
            assert agent_row.error_message == "无权审计此项目"
            for operation in (read_zip, listing, fetch, service.analyze_code, loader, audit):
                operation.assert_not_called()


async def test_worker_rejects_missing_account_and_inactive_owner_or_admin(team, rbac_sessions):
    async with rbac_sessions() as db:
        project = await db.get(Project, "repo")
        await db.execute(
            update(User).where(User.id.in_(["system_admin", "owner"])).values(is_active=False)
        )
        for user_id in ("missing", "system_admin", "owner"):
            assert await user_has_project_permission_by_id(
                db, project, user_id, ProjectPermission.SCAN
            ) == (False, False)


async def test_agent_retry_does_not_reopen_source_after_access_is_revoked(work, rbac_sessions):
    async def interrupted(*args, **kwargs):
        async with rbac_sessions() as db:
            await db.execute(delete(ProjectMember).where(ProjectMember.user_id == "member"))
            await db.commit()
        raise ConnectionError("network down")

    loader = AsyncMock(side_effect=interrupted)
    await persistence.run_v2_task_worker("member", rbac_sessions, workspace_loader=loader)
    loader.assert_awaited_once()
    async with rbac_sessions() as db:
        task = await db.get(AgentTask, "member")
        assert task.status == "failed"
        assert task.error_message == "无权审计此项目"
