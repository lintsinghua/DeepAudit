"""Exercise session revocation, credential rotation and versioned backups through the API."""

import asyncio
import base64
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import get_ident

import httpx
import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from cryptography.fernet import Fernet, InvalidToken
from fastapi import FastAPI
from jose import jwt
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# isort: split
from alembic import command
from app.api import deps
from app.api.v1.endpoints import auth, database, users
from app.core import encryption, security
from app.db.base import Base
from app.db.session import get_db
from app.models import (
    AgentFinding,
    AgentTask,
    AuditSastSignal,
    AuditSlice,
    InstantAnalysis,
    Project,
    User,
    UserConfig,
)
from app.schemas.user import UserUpdate
from app.services import zip_storage


@pytest.fixture(scope="module")
def password_hash():
    return security.get_password_hash("initial-password")


@pytest.fixture
async def sessions(tmp_path, monkeypatch, password_hash):
    monkeypatch.setattr(zip_storage.settings, "ZIP_STORAGE_PATH", str(tmp_path / "attachments"))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @sa.event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with factory() as db:
            for name in ("owner", "other", "admin"):
                db.add(
                    User(
                        id=name,
                        email=f"{name}@example.org",
                        hashed_password=password_hash,
                        is_superuser=name == "admin",
                        role="admin" if name == "admin" else "member",
                    )
                )
            await db.commit()
        yield factory
    finally:
        await engine.dispose()


@pytest.fixture
def app(sessions, mock_settings, monkeypatch):
    monkeypatch.setattr(auth, "settings", mock_settings)
    monkeypatch.setattr(deps, "settings", mock_settings)
    auth.reset_login_rate_limiter()
    api = FastAPI()
    api.include_router(auth.router, prefix="/auth")
    api.include_router(users.router, prefix="/users")
    api.include_router(database.router, prefix="/database")

    async def test_db():
        async with sessions() as db:
            yield db

    api.dependency_overrides[get_db] = test_db
    yield api
    auth.reset_login_rate_limiter()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers=bearer(security.create_access_token("owner")),
    ) as api_client:
        yield api_client


async def login(client, email="owner@example.org", password="initial-password"):
    return await client.post("/auth/login", data={"username": email, "password": password})


async def import_data(client, data):
    return await client.post(
        "/database/import",
        files={"file": ("backup.json", json.dumps({"data": data}), "application/json")},
    )


async def test_password_changes_revoke_current_and_legacy_tokens(
    client, sessions, mock_settings, monkeypatch
):
    loop_thread = get_ident()
    verify_password = security.verify_password
    verified_in = []

    def checked_verify(*args):
        verified_in.append(get_ident())
        return verify_password(*args)

    monkeypatch.setattr(security, "verify_password", checked_verify)
    legacy = jwt.encode(
        {"sub": "owner", "exp": datetime.now(UTC) + timedelta(hours=1)},
        mock_settings.SECRET_KEY,
        algorithm=security.ALGORITHM,
    )
    initial = (await login(client)).json()["access_token"]
    assert jwt.get_unverified_claims(initial)["tv"] == 0
    for token in (legacy, initial):
        assert (await client.get("/users/me", headers=bearer(token))).status_code == 200
    assert (
        await client.put("/users/me", json={"full_name": "New name"}, headers=bearer(initial))
    ).is_success
    assert (
        await client.put("/users/me", json={"password": "member-changed"}, headers=bearer(legacy))
    ).is_success
    for token in (legacy, initial):
        denied = await client.get("/users/me", headers=bearer(token))
        assert denied.status_code == 401
        assert denied.headers["WWW-Authenticate"] == "Bearer"
    assert (await login(client)).status_code == 400
    changed = (await login(client, password="member-changed")).json()["access_token"]
    assert jwt.get_unverified_claims(changed)["tv"] == 1
    assert (await client.get("/users/me", headers=bearer(changed))).is_success

    admin = (await login(client, email="admin@example.org")).json()["access_token"]
    reset = await client.put(
        "/users/owner", json={"password": "admin-reset"}, headers=bearer(admin)
    )
    assert reset.status_code == 200
    assert (await client.get("/users/me", headers=bearer(changed))).status_code == 401
    assert (await client.get("/users/me", headers=bearer(admin))).status_code == 200
    assert (await login(client, password="member-changed")).status_code == 400
    fresh = (await login(client, password="admin-reset")).json()["access_token"]
    assert jwt.get_unverified_claims(fresh)["tv"] == 2
    assert (await client.get("/users/me", headers=bearer(fresh))).is_success
    async with sessions() as db:
        assert (await db.get(User, "owner")).token_version == 2
    assert verified_in and loop_thread not in verified_in


@pytest.mark.parametrize("claim", [None, False, "0", 0.0, -1, 2**63])
async def test_invalid_token_version_is_unauthorized(client, mock_settings, claim):
    token = jwt.encode(
        {"sub": "owner", "tv": claim}, mock_settings.SECRET_KEY, algorithm=security.ALGORITHM
    )
    assert (await client.get("/users/me", headers=bearer(token))).status_code == 401


async def test_overlapping_password_changes_each_advance_the_version(client, sessions):
    async with sessions() as earlier_request:
        stale_user = await earlier_request.get(User, "owner")
        admin = bearer(security.create_access_token("admin"))
        assert (
            await client.put("/users/owner", headers=admin, json={"password": "intermediate"})
        ).is_success
        token = (await login(client, password="intermediate")).json()["access_token"]
        assert stale_user.token_version == 0
        await users.update_user_me(
            db=earlier_request, current_user=stale_user, user_in=UserUpdate(password="last")
        )
        assert stale_user.token_version == 2
    assert (await client.get("/users/me", headers=bearer(token))).status_code == 401


async def test_login_sliding_window_and_reset(app, client, monkeypatch):
    monkeypatch.setattr(auth.settings, "LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(auth.settings, "LOGIN_RATE_LIMIT_WINDOW_SECONDS", 10)
    now = 100
    monkeypatch.setattr(auth, "monotonic", lambda: now)

    assert (await login(client, " OWNER@EXAMPLE.ORG ", "wrong")).status_code == 400
    now += 4
    assert (await login(client, password="wrong")).status_code == 400
    blocked = await login(client)
    assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "6"
    assert (await login(client, email="other@example.org")).is_success
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("192.0.2.2", 1234)),
        base_url="http://test",
    ) as another_ip:
        assert (await login(another_ip)).is_success

    now += 6
    assert (await login(client)).is_success
    blocked = await login(client)
    assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "4"
    auth.reset_login_rate_limiter()
    assert (await login(client)).is_success


async def test_concurrent_login_attempts_share_a_limit(client, monkeypatch):
    monkeypatch.setattr(auth.settings, "LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 2)
    replies = await asyncio.gather(*(login(client, password="wrong") for _ in range(6)))
    assert sorted(reply.status_code for reply in replies) == [400, 400, 429, 429, 429, 429]


def test_multifernet_key_rotation_and_independent_signing_key(mock_settings):
    legacy = Fernet(
        base64.urlsafe_b64encode(hashlib.sha256(mock_settings.SECRET_KEY.encode()).digest())
    )
    mock_settings.ENCRYPTION_KEYS = ""
    legacy_value = encryption.encrypt_sensitive_data("legacy credential")
    assert legacy.decrypt(legacy_value) == b"legacy credential"

    passphrase = "first independent encryption passphrase"
    old = Fernet(base64.urlsafe_b64encode(hashlib.sha256(passphrase.encode()).digest()))
    mock_settings.ENCRYPTION_KEYS = passphrase
    old_value = encryption.encrypt_sensitive_data("personal credential")
    assert old.decrypt(old_value) == b"personal credential"
    new_key = Fernet.generate_key().decode()
    primary = Fernet(new_key)
    mock_settings.ENCRYPTION_KEYS = f" {new_key}, , {passphrase} "
    assert encryption.decrypt_sensitive_data(legacy_value) == "legacy credential"
    assert encryption.decrypt_sensitive_data(old_value) == "personal credential"
    assert primary.decrypt(encryption.encrypt_sensitive_data("new credential")) == b"new credential"
    rotated = encryption.reencrypt_value(old_value)
    assert old.extract_timestamp(old_value) == primary.extract_timestamp(rotated)
    assert primary.decrypt(rotated) == b"personal credential"
    with pytest.raises(InvalidToken):
        old.decrypt(rotated)
    rotated_legacy = encryption.reencrypt_value(legacy_value)

    mock_settings.ENCRYPTION_KEYS = new_key
    mock_settings.SECRET_KEY = "independently-rotated-signing-secret"
    assert encryption.decrypt_sensitive_data(rotated) == "personal credential"
    assert encryption.decrypt_sensitive_data(rotated_legacy) == "legacy credential"
    assert primary.decrypt(encryption.reencrypt_value("legacy plaintext")) == b"legacy plaintext"


def test_corrupt_fernet_warning_omits_the_credential(caplog):
    with caplog.at_level(logging.WARNING, logger=encryption.__name__):
        assert encryption.decrypt_sensitive_data("legacy plaintext") == "legacy plaintext"
        assert not caplog.records
        unknown = Fernet(Fernet.generate_key()).encrypt(b"private credential").decode()
        assert encryption.decrypt_sensitive_data(unknown) == unknown
        assert "Cannot decrypt Fernet credential" in caplog.text
        with pytest.raises(InvalidToken):
            encryption.reencrypt_value(unknown)
    assert unknown not in caplog.text and "private credential" not in caplog.text
    # In a normal settings update, a provider's opaque credential can itself be a Fernet token.
    saved = encryption.encrypt_config({"llmApiKey": unknown}, encryption.SENSITIVE_LLM_FIELDS)
    assert encryption.decrypt_config(saved, encryption.SENSITIVE_LLM_FIELDS)["llmApiKey"] == unknown


async def test_import_encrypts_new_merged_and_already_encrypted_config(client, sessions):
    incoming = {
        "user": {"id": "owner"},
        "version": "1.0",
        "user_config": {
            "llm_config": {
                "openaiApiKey": "llm-secret",
                "llmCustomHeaders": {"Authorization": "header-secret"},
            },
            "other_config": {
                "githubToken": "git-secret",
                "theme": "dark",
                "embedding_config": {"provider": "local", "api_key": "embedding-secret"},
            },
        },
    }
    assert (await import_data(client, incoming)).is_success
    async with sessions() as db:
        row = await db.scalar(sa.select(UserConfig).where(UserConfig.user_id == "owner"))
        assert not any(
            word in row.llm_config + row.other_config
            for word in ("llm-secret", "header-secret", "git-secret", "embedding-secret")
        )
        llm = encryption.decrypt_config(json.loads(row.llm_config), encryption.SENSITIVE_LLM_FIELDS)
        assert llm["openaiApiKey"] == "llm-secret"
        assert json.loads(llm["llmCustomHeaders"]) == {"Authorization": "header-secret"}
        other = json.loads(row.other_config)
        assert encryption.decrypt_sensitive_data(other["githubToken"]) == "git-secret"
        assert (
            encryption.decrypt_sensitive_data(other["embedding_config"]["api_key"])
            == "embedding-secret"
        )

    backup = (await client.get("/database/export")).json()["data"]
    assert "api_key" not in backup["user_config"]["other_config"]["embedding_config"]
    backup["user_config"]["other_config"]["gitlabToken"] = "another-secret"
    assert (await import_data(client, backup)).is_success
    async with sessions() as db:
        row = await db.scalar(sa.select(UserConfig).where(UserConfig.user_id == "owner"))
        llm = json.loads(row.llm_config)
        assert encryption.decrypt_sensitive_data(llm["openaiApiKey"]) == "llm-secret"
        other = json.loads(row.other_config)
        assert "another-secret" not in row.other_config
        assert encryption.decrypt_sensitive_data(other["gitlabToken"]) == "another-secret"
        assert encryption.decrypt_sensitive_data(other["githubToken"]) == "git-secret"
        assert (
            encryption.decrypt_sensitive_data(other["embedding_config"]["api_key"])
            == "embedding-secret"
        )
        assert other["theme"] == "dark"


async def test_v2_export_clear_import_round_trip(client, sessions):
    when = datetime(2025, 3, 1, 12, 13, 14, 567890)
    result = {"issues": [{"line": 7, "labels": ["review", "记录"]}], "metrics": [False, None, 2.5]}
    async with sessions() as db:
        db.add_all(
            [
                Project(id="project", name="Owned project", owner_id="owner"),
                Project(id="private", name="Other project", owner_id="other"),
            ]
        )
        await db.flush()
        db.add_all(
            [
                AgentTask(
                    id="task",
                    project_id="project",
                    created_by="owner",
                    name="Review",
                    status="completed",
                    created_at=when,
                    updated_at=when,
                    started_at=when,
                    completed_at=when,
                    audit_scope={"paths": ["src"]},
                    target_files=["one.py"],
                    repo_stats={"files": 2},
                    audit_plan=[{"step": 1}],
                    findings_count=1,
                    slices_total=1,
                    slices_completed=1,
                    signals_total=1,
                    signals_triaged=1,
                    tokens_used=42,
                    token_budget=sa.null(),
                    timeout_seconds=sa.null(),
                    security_score=sa.null(),
                ),
                AgentTask(id="private-task", project_id="private", created_by="owner"),
            ]
        )
        await db.flush()
        db.add_all(
            [
                AuditSlice(
                    id="slice",
                    task_id="task",
                    slice_key="slice-auth",
                    slice_type="endpoint",
                    title="Auth slice",
                    priority="P0",
                    target_files=["one.py"],
                    entry_points=["one.py:login"],
                    signal_ids=["sig-1"],
                    status="completed",
                    assigned_agent_id="hunter-1",
                    findings_count=1,
                    duration_ms=250,
                    created_at=when,
                    started_at=when,
                    completed_at=when,
                ),
                AuditSlice(
                    id="private-slice",
                    task_id="private-task",
                    slice_key="private-slice",
                    slice_type="source",
                    title="Private slice",
                ),
                AuditSastSignal(
                    id="signal",
                    task_id="task",
                    tool_name="bandit",
                    rule_id="B608",
                    cwe_id="CWE-89",
                    severity="high",
                    file_path="one.py",
                    line_start=7,
                    line_end=8,
                    message="Potential SQL issue",
                    snippet="cursor.execute(query)",
                    cluster_key="sql:one.py",
                    triage_status="confirmed",
                    linked_finding_id="finding",
                    raw_metadata={"signal_id": "sig-1", "confidence": "high"},
                    created_at=when,
                ),
                AuditSastSignal(
                    id="private-signal",
                    task_id="private-task",
                    tool_name="bandit",
                    rule_id="B101",
                    severity="low",
                    file_path="private.py",
                    message="Private signal",
                ),
            ]
        )
        await db.flush()
        db.add_all(
            [
                AgentFinding(
                    id="finding",
                    task_id="task",
                    slice_id="slice",
                    signal_id="signal",
                    vulnerability_type="other",
                    severity="low",
                    title="Review note",
                    created_at=when,
                    updated_at=when,
                    verified_at=when,
                    is_verified=True,
                    file_path="one.py",
                    line_start=7,
                    tags=["review"],
                    evidence_chain=[{"line": 7}],
                    verification_result={"confirmed": True},
                    finding_metadata={"notes": [None, False]},
                    ai_confidence=0.75,
                ),
                AgentFinding(
                    id="private-finding",
                    task_id="private-task",
                    slice_id="private-slice",
                    signal_id="private-signal",
                    vulnerability_type="other",
                    severity="low",
                    title="Private note",
                ),
                InstantAnalysis(
                    id="analysis",
                    user_id="owner",
                    language="python",
                    created_at=when,
                    issues_count=1,
                    quality_score=85.5,
                    analysis_time=0.25,
                    analysis_result=json.dumps(result),
                ),
                InstantAnalysis(id="private-analysis", user_id="other", language="go"),
            ]
        )
        await db.commit()

    exported = (await client.get("/database/export")).json()["data"]
    assert exported["version"] == "2.0"
    assert [row["id"] for row in exported["projects"]] == ["project"]
    assert [row["id"] for row in exported["agent_tasks"]] == ["task"]
    assert [row["id"] for row in exported["audit_slices"]] == ["slice"]
    assert [row["id"] for row in exported["audit_sast_signals"]] == ["signal"]
    assert [row["id"] for row in exported["agent_findings"]] == ["finding"]
    assert [row["id"] for row in exported["instant_analyses"]] == ["analysis"]
    assert exported["agent_tasks"][0]["completed_at"] == when.isoformat()
    assert exported["audit_slices"][0]["completed_at"] == when.isoformat()
    assert exported["audit_sast_signals"][0]["linked_finding_id"] == "finding"
    assert exported["agent_findings"][0]["slice_id"] == "slice"
    assert exported["agent_findings"][0]["signal_id"] == "signal"
    assert exported["instant_analyses"][0]["analysis_result"] == result
    assert (await client.delete("/database/clear")).is_success
    async with sessions() as db:
        for model, removed, kept in (
            (Project, "project", "private"),
            (AgentTask, "task", "private-task"),
            (AuditSlice, "slice", "private-slice"),
            (AuditSastSignal, "signal", "private-signal"),
            (AgentFinding, "finding", "private-finding"),
            (InstantAnalysis, "analysis", "private-analysis"),
        ):
            assert await db.get(model, removed) is None
            assert await db.get(model, kept) is not None

    imported = (await import_data(client, exported)).json()["imported"]
    assert all(
        imported[key] == 1
        for key in (
            "projects",
            "agent_tasks",
            "audit_slices",
            "audit_sast_signals",
            "agent_findings",
            "analyses",
        )
    )
    async with sessions() as db:
        task = await db.get(AgentTask, "task")
        audit_slice = await db.get(AuditSlice, "slice")
        signal = await db.get(AuditSastSignal, "signal")
        finding = await db.get(AgentFinding, "finding")
        analysis = await db.get(InstantAnalysis, "analysis")
        assert task.project_id == "project" and task.created_by == "owner"
        assert task.audit_scope == {"paths": ["src"]} and task.completed_at == when
        assert task.token_budget is None and task.timeout_seconds is None
        assert audit_slice.task_id == task.id and audit_slice.slice_key == "slice-auth"
        assert audit_slice.target_files == ["one.py"] and audit_slice.signal_ids == ["sig-1"]
        assert audit_slice.started_at == when and audit_slice.completed_at == when
        assert signal.task_id == task.id and signal.rule_id == "B608"
        assert signal.linked_finding_id == finding.id
        assert signal.raw_metadata == {"signal_id": "sig-1", "confidence": "high"}
        assert signal.created_at == when
        assert finding.task_id == task.id and finding.evidence_chain == [{"line": 7}]
        assert finding.slice_id == audit_slice.id and finding.signal_id == signal.id
        assert finding.verified_at == when
        assert json.loads(analysis.analysis_result) == result
    restored = (await client.get("/database/export")).json()["data"]
    for key in (
        "projects",
        "agent_tasks",
        "audit_slices",
        "audit_sast_signals",
        "agent_findings",
        "instant_analyses",
    ):
        assert restored[key] == exported[key]
    repeated = (await import_data(client, exported)).json()["imported"]
    assert all(
        repeated[key] == 0
        for key in (
            "projects",
            "agent_tasks",
            "audit_slices",
            "audit_sast_signals",
            "agent_findings",
            "analyses",
        )
    )


@pytest.mark.parametrize("collision", ["zip_alias", "foreign_project"])
async def test_remapped_project_task_and_finding_keep_their_owner(
    client, sessions, monkeypatch, collision
):
    other_project_id = "restore" if collision == "foreign_project" else "other-project"
    async with sessions() as db:
        db.add(Project(id=other_project_id, owner_id="other", name="Private"))
        await db.flush()
        db.add(
            AgentTask(
                id="task", project_id=other_project_id, created_by="other", name="Private task"
            )
        )
        await db.flush()
        db.add_all(
            [
                AuditSlice(
                    id="slice",
                    task_id="task",
                    slice_key="private",
                    slice_type="source",
                    title="Private slice",
                ),
                AuditSastSignal(
                    id="signal",
                    task_id="task",
                    tool_name="review",
                    rule_id="private-rule",
                    severity="low",
                    file_path="private.py",
                    message="Private signal",
                    linked_finding_id="finding",
                ),
            ]
        )
        await db.flush()
        db.add(
            AgentFinding(
                id="finding",
                task_id="task",
                slice_id="slice",
                signal_id="signal",
                title="Private finding",
                vulnerability_type="other",
                severity="low",
            )
        )
        await db.commit()
    # Exercise the case-insensitive ZIP alias path on all test filesystems.
    if collision == "zip_alias":
        monkeypatch.setattr(
            database, "zip_id_aliases_existing_files", lambda project_id: project_id == "restore"
        )
    data = {
        "user": {"id": "owner"},
        "version": "2.0",
        "projects": [{"id": "restore", "name": "Restored", "source_type": "zip"}],
        "agent_tasks": [
            {"id": "task", "project_id": "restore", "created_by": "other", "name": "Restored task"}
        ],
        "audit_slices": [
            {
                "id": "slice",
                "task_id": "task",
                "slice_key": "restored",
                "slice_type": "endpoint",
                "title": "Restored slice",
            }
        ],
        "audit_sast_signals": [
            {
                "id": "signal",
                "task_id": "task",
                "tool_name": "bandit",
                "rule_id": "restored-rule",
                "severity": "medium",
                "file_path": "restored.py",
                "message": "Restored signal",
                "linked_finding_id": "finding",
            }
        ],
        "agent_findings": [
            {
                "id": "finding",
                "task_id": "task",
                "slice_id": "slice",
                "signal_id": "signal",
                "title": "Restored finding",
                "vulnerability_type": "other",
                "severity": "low",
            }
        ],
    }
    first = (await import_data(client, data)).json()["imported"]
    assert all(
        first[key] == 1
        for key in (
            "projects",
            "agent_tasks",
            "audit_slices",
            "audit_sast_signals",
            "agent_findings",
        )
    )
    repeated = (await import_data(client, data)).json()["imported"]
    assert all(
        repeated[key] == 0
        for key in (
            "projects",
            "agent_tasks",
            "audit_slices",
            "audit_sast_signals",
            "agent_findings",
        )
    )
    async with sessions() as db:
        project = await db.scalar(sa.select(Project).where(Project.owner_id == "owner"))
        task = await db.scalar(sa.select(AgentTask).where(AgentTask.project_id == project.id))
        audit_slice = await db.scalar(sa.select(AuditSlice).where(AuditSlice.task_id == task.id))
        signal = await db.scalar(
            sa.select(AuditSastSignal).where(AuditSastSignal.task_id == task.id)
        )
        finding = await db.scalar(sa.select(AgentFinding).where(AgentFinding.task_id == task.id))
        assert project.id != "restore" and not await zip_storage.has_project_zip(
            project.id, "owner"
        )
        assert task.id != "task" and task.created_by == "owner" and task.name == "Restored task"
        assert audit_slice.id != "slice" and audit_slice.title == "Restored slice"
        assert signal.id != "signal" and signal.message == "Restored signal"
        assert finding.id != "finding" and finding.title == "Restored finding"
        assert finding.slice_id == audit_slice.id and finding.signal_id == signal.id
        assert signal.linked_finding_id == finding.id
        assert (await db.get(AgentTask, "task")).name == "Private task"
        assert (await db.get(AuditSlice, "slice")).title == "Private slice"
        assert (await db.get(AuditSastSignal, "signal")).message == "Private signal"
        assert (await db.get(AuditSastSignal, "signal")).linked_finding_id == "finding"
        assert (await db.get(AgentFinding, "finding")).title == "Private finding"


@pytest.mark.parametrize(
    "section,record",
    [
        ("agent_tasks", {"id": "new-task", "project_id": "private-project", "created_by": "owner"}),
        (
            "audit_slices",
            {
                "id": "new-slice",
                "task_id": "private-task",
                "slice_key": "src",
                "slice_type": "source",
                "title": "Slice",
            },
        ),
        (
            "audit_sast_signals",
            {
                "id": "new-signal",
                "task_id": "private-task",
                "tool_name": "bandit",
                "rule_id": "B101",
                "severity": "low",
                "file_path": "a.py",
                "message": "Signal",
            },
        ),
        (
            "agent_findings",
            {
                "id": "new-finding",
                "task_id": "private-task",
                "vulnerability_type": "other",
                "severity": "low",
                "title": "Note",
            },
        ),
    ],
)
async def test_import_denies_foreign_agent_parents_and_rolls_back(
    client, sessions, section, record
):
    async with sessions() as db:
        db.add(Project(id="private-project", owner_id="other", name="Private"))
        await db.flush()
        db.add(AgentTask(id="private-task", project_id="private-project", created_by="owner"))
        await db.commit()
    data = {
        "user": {"id": "owner"},
        "version": "2.0",
        "projects": [{"id": "rolled-back", "name": "Discarded"}],
        section: [record],
    }
    assert (await import_data(client, data)).status_code == 403
    async with sessions() as db:
        assert await db.get(Project, "rolled-back") is None
        assert await db.get(AgentTask, "new-task") is None
        assert await db.get(AuditSlice, "new-slice") is None
        assert await db.get(AuditSastSignal, "new-signal") is None
        assert await db.get(AgentFinding, "new-finding") is None


async def test_finding_links_are_scoped_to_the_restored_task(client, sessions):
    async with sessions() as db:
        db.add_all([Project(id=who, owner_id=who, name=who) for who in ("owner", "other")])
        await db.flush()
        db.add_all(
            [AgentTask(id=who, project_id=who, created_by=who) for who in ("owner", "other")]
        )
        await db.flush()
        for who in ("owner", "other"):
            db.add(
                AuditSlice(
                    id=who, task_id=who, slice_key="src", slice_type="source", title="Source"
                )
            )
            db.add(
                AuditSastSignal(
                    id=who,
                    task_id=who,
                    tool_name="review",
                    rule_id="quality",
                    severity="low",
                    file_path="one.py",
                    message="Review note",
                )
            )
            db.add(
                AgentFinding(
                    id=f"{who}-existing",
                    task_id=who,
                    title="Existing",
                    vulnerability_type="other",
                    severity="low",
                )
            )
        await db.commit()
    finding = {
        "id": "review",
        "task_id": "owner",
        "title": "Note",
        "vulnerability_type": "other",
        "severity": "low",
    }
    data = {"user": {"id": "owner"}, "version": "2.0", "agent_findings": [finding]}
    for field in ("slice_id", "signal_id"):
        finding[field] = "other"
        assert (await import_data(client, data)).status_code == 403
        finding[field] = "owner"
    assert (await import_data(client, data)).is_success
    async with sessions() as db:
        restored = await db.get(AgentFinding, "review")
        assert restored.slice_id == restored.signal_id == "owner"
    # A backup with unavailable optional references can still restore the finding.
    finding.update(id="without-links", slice_id="missing", signal_id="missing")
    assert (await import_data(client, data)).is_success
    async with sessions() as db:
        restored = await db.get(AgentFinding, "without-links")
        assert restored.slice_id is None and restored.signal_id is None

    # AuditSastSignal.linked_finding_id enforces the same task scope and optional fallback.
    signal = {
        "id": "linked-signal",
        "task_id": "owner",
        "tool_name": "bandit",
        "rule_id": "B101",
        "severity": "low",
        "file_path": "one.py",
        "message": "Signal",
        "linked_finding_id": "other-existing",
    }
    signal_data = {"user": {"id": "owner"}, "version": "2.0", "audit_sast_signals": [signal]}
    assert (await import_data(client, signal_data)).status_code == 403
    signal["linked_finding_id"] = "owner-existing"
    assert (await import_data(client, signal_data)).is_success
    async with sessions() as db:
        assert (
            await db.get(AuditSastSignal, "linked-signal")
        ).linked_finding_id == "owner-existing"
    signal["linked_finding_id"] = "other-existing"
    assert (await import_data(client, signal_data)).status_code == 403
    signal.update(id="signal-without-finding", linked_finding_id="missing")
    assert (await import_data(client, signal_data)).is_success
    async with sessions() as db:
        assert (await db.get(AuditSastSignal, "signal-without-finding")).linked_finding_id is None


async def test_legacy_v2_backup_without_slices_or_signals_and_validation(client, sessions):
    async with sessions() as db:
        db.add(Project(id="proj", owner_id="owner", name="Owned"))
        await db.flush()
        db.add(AgentTask(id="t1", project_id="proj", created_by="owner"))
        await db.flush()
        db.add(AuditSlice(id="sl1", task_id="t1", slice_key="k", slice_type="source", title="S"))
        db.add(
            AuditSastSignal(
                id="sg1",
                task_id="t1",
                tool_name="bandit",
                rule_id="B1",
                severity="low",
                file_path="a.py",
                message="M",
            )
        )
        await db.flush()
        db.add(
            AgentFinding(
                id="f1",
                task_id="t1",
                slice_id="sl1",
                signal_id="sg1",
                vulnerability_type="other",
                severity="low",
                title="Finding",
            )
        )
        await db.commit()

    legacy_v2 = (await client.get("/database/export")).json()["data"]
    legacy_v2.pop("audit_slices")
    legacy_v2.pop("audit_sast_signals")
    assert (await client.delete("/database/clear")).is_success

    imported = (await import_data(client, legacy_v2)).json()["imported"]
    assert imported["projects"] == 1
    assert imported["agent_tasks"] == 1
    assert imported["audit_slices"] == 0
    assert imported["audit_sast_signals"] == 0
    assert imported["agent_findings"] == 1
    async with sessions() as db:
        finding = await db.get(AgentFinding, "f1")
        assert finding is not None and finding.slice_id is None and finding.signal_id is None

    # Cross-task reference within the same user's backup is denied and rolled back.
    cross_task = {
        "user": {"id": "owner"},
        "version": "2.0",
        "agent_tasks": [
            {"id": "task-a", "project_id": "proj"},
            {"id": "task-b", "project_id": "proj"},
        ],
        "audit_slices": [
            {
                "id": "slice-a",
                "task_id": "task-a",
                "slice_key": "a",
                "slice_type": "source",
                "title": "A",
            }
        ],
        "agent_findings": [
            {
                "id": "finding-b",
                "task_id": "task-b",
                "slice_id": "slice-a",
                "vulnerability_type": "other",
                "severity": "low",
                "title": "Cross-task",
            }
        ],
    }
    assert (await import_data(client, cross_task)).status_code == 403
    async with sessions() as db:
        assert await db.get(AgentTask, "task-a") is None
        assert await db.get(AuditSlice, "slice-a") is None

    # Duplicate slice ID within the same task is idempotent; across different tasks is rejected.
    dup_same_task = {
        "user": {"id": "owner"},
        "version": "2.0",
        "audit_slices": [
            {
                "id": "dup-sl",
                "task_id": "t1",
                "slice_key": "k",
                "slice_type": "source",
                "title": "Dup",
            },
            {
                "id": "dup-sl",
                "task_id": "t1",
                "slice_key": "k",
                "slice_type": "source",
                "title": "Dup",
            },
        ],
    }
    assert (await import_data(client, dup_same_task)).json()["imported"]["audit_slices"] == 1

    dup_diff_tasks = {
        "user": {"id": "owner"},
        "version": "2.0",
        "agent_tasks": [{"id": "t2", "project_id": "proj"}],
        "audit_slices": [
            {
                "id": "dup-cross",
                "task_id": "t1",
                "slice_key": "k",
                "slice_type": "source",
                "title": "One",
            },
            {
                "id": "dup-cross",
                "task_id": "t2",
                "slice_key": "k",
                "slice_type": "source",
                "title": "Two",
            },
        ],
    }
    assert (await import_data(client, dup_diff_tasks)).status_code == 400
    async with sessions() as db:
        assert await db.get(AgentTask, "t2") is None

    # Malformed non-string or path-like reference IDs fail with 400 rather than 500.
    for bad_ref in ({"bad": 1}, "../escape", "x" * 37):
        bad_payload = {
            "user": {"id": "owner"},
            "version": "2.0",
            "agent_findings": [
                {
                    "id": "bad-ref-finding",
                    "task_id": "t1",
                    "slice_id": bad_ref,
                    "vulnerability_type": "other",
                    "severity": "low",
                    "title": "Bad",
                }
            ],
        }
        assert (await import_data(client, bad_payload)).status_code == 400


@pytest.mark.parametrize("version", [None, "1.0", "1.0.0"])
async def test_legacy_metadata_only_analysis_import(client, sessions, version):
    data = {
        "user": {"id": "owner"},
        "instant_analyses": [{"id": "legacy", "language": "python", "issues_count": 2}],
    }
    if version is not None:
        data["version"] = version
    assert (await import_data(client, data)).is_success
    async with sessions() as db:
        analysis = await db.get(InstantAnalysis, "legacy")
        assert analysis.issues_count == 2 and json.loads(analysis.analysis_result) == {}
    data["version"] = "99.0"
    assert (await import_data(client, data)).status_code == 400


def test_alembic_012_upgrade_and_downgrade(tmp_path, mock_settings):
    path = tmp_path / "migration.db"
    mock_settings.DATABASE_URL = f"sqlite+aiosqlite:///{path}"
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    previous = "011_add_agent_events_seq_index"
    revision = "012_add_user_token_version"
    engine = sa.create_engine(f"sqlite:///{path}")
    insert_user = sa.text(
        "INSERT INTO users (id, email, hashed_password) VALUES (:id, :email, 'unused')"
    )
    try:
        command.upgrade(config, previous)
        with engine.begin() as conn:
            conn.execute(insert_user, {"id": "existing", "email": "existing@example.org"})
        command.upgrade(config, revision)
        with engine.begin() as conn:
            assert MigrationContext.configure(conn).get_current_revision() == revision
            columns = {column["name"]: column for column in sa.inspect(conn).get_columns("users")}
            assert not columns["token_version"]["nullable"]
            conn.execute(insert_user, {"id": "new", "email": "new@example.org"})
            assert conn.execute(sa.text("SELECT token_version FROM users")).scalars().all() == [
                0,
                0,
            ]
        command.downgrade(config, previous)
        with engine.connect() as conn:
            assert MigrationContext.configure(conn).get_current_revision() == previous
            assert "token_version" not in {
                column["name"] for column in sa.inspect(conn).get_columns("users")
            }
            assert conn.scalar(sa.text("SELECT count(*) FROM users")) == 2
    finally:
        engine.dispose()
