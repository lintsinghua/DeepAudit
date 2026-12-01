"""Exercise session revocation, credential rotation and versioned backups through the API."""

import asyncio
import base64
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import get_ident

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from cryptography.fernet import Fernet, InvalidToken
from fastapi import FastAPI
from jose import jwt
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import deps
from app.api.v1.endpoints import auth, database, users
from app.core import encryption, security
from app.db.base import Base
from app.db.session import get_db
from app.models import AgentFinding, AgentTask, AuditSastSignal, AuditSlice, InstantAnalysis, Project, User, UserConfig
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
                db.add(User(id=name, email=f"{name}@example.org", hashed_password=password_hash,
                            is_superuser=name == "admin"))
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
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        headers=bearer(security.create_access_token("owner")),
    ) as api_client:
        yield api_client


async def login(client, email="owner@example.org", password="initial-password"):
    return await client.post("/auth/login", data={"username": email, "password": password})


async def import_data(client, data):
    return await client.post(
        "/database/import", files={"file": ("backup.json", json.dumps({"data": data}), "application/json")},
    )


async def test_password_changes_revoke_current_and_legacy_tokens(client, sessions, mock_settings, monkeypatch):
    loop_thread = get_ident()
    verify_password = security.verify_password
    verified_in = []

    def checked_verify(*args):
        verified_in.append(get_ident())
        return verify_password(*args)

    monkeypatch.setattr(security, "verify_password", checked_verify)
    legacy = jwt.encode(
        {"sub": "owner", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        mock_settings.SECRET_KEY, algorithm=security.ALGORITHM,
    )
    initial = (await login(client)).json()["access_token"]
    assert jwt.get_unverified_claims(initial)["tv"] == 0
    for token in (legacy, initial):
        assert (await client.get("/users/me", headers=bearer(token))).status_code == 200
    assert (await client.put("/users/me", json={"full_name": "New name"}, headers=bearer(initial))).is_success
    assert (await client.put("/users/me", json={"password": "member-changed"}, headers=bearer(legacy))).is_success
    for token in (legacy, initial):
        denied = await client.get("/users/me", headers=bearer(token))
        assert denied.status_code == 401
        assert denied.headers["WWW-Authenticate"] == "Bearer"
    assert (await login(client)).status_code == 400
    changed = (await login(client, password="member-changed")).json()["access_token"]
    assert jwt.get_unverified_claims(changed)["tv"] == 1
    assert (await client.get("/users/me", headers=bearer(changed))).is_success

    admin = (await login(client, email="admin@example.org")).json()["access_token"]
    reset = await client.put("/users/owner", json={"password": "admin-reset"}, headers=bearer(admin))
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
    token = jwt.encode({"sub": "owner", "tv": claim}, mock_settings.SECRET_KEY, algorithm=security.ALGORITHM)
    assert (await client.get("/users/me", headers=bearer(token))).status_code == 401


async def test_overlapping_password_changes_each_advance_the_version(client, sessions):
    async with sessions() as earlier_request:
        stale_user = await earlier_request.get(User, "owner")
        admin = bearer(security.create_access_token("admin"))
        assert (await client.put("/users/owner", headers=admin, json={"password": "intermediate"})).is_success
        token = (await login(client, password="intermediate")).json()["access_token"]
        assert stale_user.token_version == 0
        await users.update_user_me(db=earlier_request, current_user=stale_user, user_in=UserUpdate(password="last"))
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
        transport=httpx.ASGITransport(app=app, client=("192.0.2.2", 1234)), base_url="http://test",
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
    legacy = Fernet(base64.urlsafe_b64encode(hashlib.sha256(mock_settings.SECRET_KEY.encode()).digest()))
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
        "user": {"id": "owner"}, "version": "1.0",
        "user_config": {
            "llm_config": {"openaiApiKey": "llm-secret", "llmCustomHeaders": {"Authorization": "header-secret"}},
            "other_config": {"githubToken": "git-secret", "theme": "dark",
                             "embedding_config": {"provider": "local", "api_key": "embedding-secret"}},
        },
    }
    assert (await import_data(client, incoming)).is_success
    async with sessions() as db:
        row = await db.scalar(sa.select(UserConfig).where(UserConfig.user_id == "owner"))
        assert not any(word in row.llm_config + row.other_config
                       for word in ("llm-secret", "header-secret", "git-secret", "embedding-secret"))
        llm = encryption.decrypt_config(json.loads(row.llm_config), encryption.SENSITIVE_LLM_FIELDS)
        assert llm["openaiApiKey"] == "llm-secret"
        assert json.loads(llm["llmCustomHeaders"]) == {"Authorization": "header-secret"}
        other = json.loads(row.other_config)
        assert encryption.decrypt_sensitive_data(other["githubToken"]) == "git-secret"
        assert encryption.decrypt_sensitive_data(other["embedding_config"]["api_key"]) == "embedding-secret"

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
        assert encryption.decrypt_sensitive_data(other["embedding_config"]["api_key"]) == "embedding-secret"
        assert other["theme"] == "dark"


async def test_v2_export_clear_import_round_trip(client, sessions):
    when = datetime(2025, 3, 1, 12, 13, 14, 567890)
    result = {"issues": [{"line": 7, "labels": ["review", "记录"]}], "metrics": [False, None, 2.5]}
    async with sessions() as db:
        db.add_all([Project(id="project", name="Owned project", owner_id="owner"),
                    Project(id="private", name="Other project", owner_id="other")])
        await db.flush()
        db.add_all([
            AgentTask(id="task", project_id="project", created_by="owner", name="Review", status="completed",
                      created_at=when, updated_at=when, started_at=when, completed_at=when,
                      audit_scope={"paths": ["src"]}, target_files=["one.py"], repo_stats={"files": 2},
                      audit_plan=[{"step": 1}], findings_count=1, tokens_used=42,
                      token_budget=sa.null(), timeout_seconds=sa.null(), security_score=sa.null()),
            AgentTask(id="private-task", project_id="private", created_by="owner"),
        ])
        await db.flush()
        db.add_all([
            AgentFinding(id="finding", task_id="task", vulnerability_type="other", severity="low",
                         title="Review note", created_at=when, updated_at=when, verified_at=when,
                         is_verified=True, file_path="one.py", line_start=7, tags=["review"],
                         evidence_chain=[{"line": 7}], verification_result={"confirmed": True},
                         finding_metadata={"notes": [None, False]}, ai_confidence=0.75),
            AgentFinding(id="private-finding", task_id="private-task", vulnerability_type="other",
                         severity="low", title="Private note"),
            InstantAnalysis(id="analysis", user_id="owner", language="python", created_at=when,
                            issues_count=1, quality_score=85.5, analysis_time=0.25, analysis_result=json.dumps(result)),
            InstantAnalysis(id="private-analysis", user_id="other", language="go"),
        ])
        await db.commit()

    exported = (await client.get("/database/export")).json()["data"]
    assert exported["version"] == "2.0"
    assert [row["id"] for row in exported["projects"]] == ["project"]
    assert [row["id"] for row in exported["agent_tasks"]] == ["task"]
    assert [row["id"] for row in exported["agent_findings"]] == ["finding"]
    assert [row["id"] for row in exported["instant_analyses"]] == ["analysis"]
    assert exported["agent_tasks"][0]["completed_at"] == when.isoformat()
    assert exported["instant_analyses"][0]["analysis_result"] == result
    assert (await client.delete("/database/clear")).is_success
    async with sessions() as db:
        for model, removed, kept in ((Project, "project", "private"), (AgentTask, "task", "private-task"),
                                     (AgentFinding, "finding", "private-finding"),
                                     (InstantAnalysis, "analysis", "private-analysis")):
            assert await db.get(model, removed) is None
            assert await db.get(model, kept) is not None

    imported = (await import_data(client, exported)).json()["imported"]
    assert all(imported[key] == 1 for key in ("projects", "agent_tasks", "agent_findings", "analyses"))
    async with sessions() as db:
        task = await db.get(AgentTask, "task")
        finding = await db.get(AgentFinding, "finding")
        analysis = await db.get(InstantAnalysis, "analysis")
        assert task.project_id == "project" and task.created_by == "owner"
        assert task.audit_scope == {"paths": ["src"]} and task.completed_at == when
        assert task.token_budget is None and task.timeout_seconds is None
        assert finding.task_id == task.id and finding.evidence_chain == [{"line": 7}]
        assert finding.verified_at == when
        assert json.loads(analysis.analysis_result) == result
    restored = (await client.get("/database/export")).json()["data"]
    for key in ("projects", "agent_tasks", "agent_findings", "instant_analyses"):
        assert restored[key] == exported[key]
    repeated = (await import_data(client, exported)).json()["imported"]
    assert all(repeated[key] == 0 for key in ("projects", "agent_tasks", "agent_findings", "analyses"))


@pytest.mark.parametrize("collision", ["zip_alias", "foreign_project"])
async def test_remapped_project_task_and_finding_keep_their_owner(client, sessions, monkeypatch, collision):
    other_project_id = "restore" if collision == "foreign_project" else "other-project"
    async with sessions() as db:
        db.add(Project(id=other_project_id, owner_id="other", name="Private"))
        await db.flush()
        db.add(AgentTask(id="task", project_id=other_project_id, created_by="other", name="Private task"))
        await db.flush()
        db.add(AgentFinding(id="finding", task_id="task", title="Private finding",
                            vulnerability_type="other", severity="low"))
        await db.commit()
    # Exercise the case-insensitive ZIP alias path on all test filesystems.
    if collision == "zip_alias":
        monkeypatch.setattr(database, "zip_id_aliases_existing_files", lambda project_id: project_id == "restore")
    data = {
        "user": {"id": "owner"}, "version": "2.0",
        "projects": [{"id": "restore", "name": "Restored", "source_type": "zip"}],
        "agent_tasks": [{"id": "task", "project_id": "restore", "created_by": "other", "name": "Restored task"}],
        "agent_findings": [{"id": "finding", "task_id": "task", "title": "Restored finding",
                            "vulnerability_type": "other", "severity": "low"}],
    }
    assert (await import_data(client, data)).is_success
    repeated = (await import_data(client, data)).json()["imported"]
    assert all(repeated[key] == 0 for key in ("projects", "agent_tasks", "agent_findings"))
    async with sessions() as db:
        project = await db.scalar(sa.select(Project).where(Project.owner_id == "owner"))
        task = await db.scalar(sa.select(AgentTask).where(AgentTask.project_id == project.id))
        finding = await db.scalar(sa.select(AgentFinding).where(AgentFinding.task_id == task.id))
        assert project.id != "restore" and not await zip_storage.has_project_zip(project.id, "owner")
        assert task.id != "task" and task.created_by == "owner" and task.name == "Restored task"
        assert finding.id != "finding" and finding.title == "Restored finding"
        assert (await db.get(AgentTask, "task")).name == "Private task"
        assert (await db.get(AgentFinding, "finding")).title == "Private finding"


@pytest.mark.parametrize("section,record", [
    ("agent_tasks", {"id": "new-task", "project_id": "private-project", "created_by": "owner"}),
    ("agent_findings", {"id": "new-finding", "task_id": "private-task",
                        "vulnerability_type": "other", "severity": "low", "title": "Note"}),
])
async def test_import_denies_foreign_agent_parents_and_rolls_back(client, sessions, section, record):
    async with sessions() as db:
        db.add(Project(id="private-project", owner_id="other", name="Private"))
        await db.flush()
        db.add(AgentTask(id="private-task", project_id="private-project", created_by="owner"))
        await db.commit()
    data = {"user": {"id": "owner"}, "version": "2.0",
            "projects": [{"id": "rolled-back", "name": "Discarded"}], section: [record]}
    assert (await import_data(client, data)).status_code == 403
    async with sessions() as db:
        assert await db.get(Project, "rolled-back") is None
        assert await db.get(AgentTask, "new-task") is None
        assert await db.get(AgentFinding, "new-finding") is None


async def test_finding_links_are_scoped_to_the_restored_task(client, sessions):
    async with sessions() as db:
        db.add_all([Project(id=who, owner_id=who, name=who) for who in ("owner", "other")])
        await db.flush()
        db.add_all([AgentTask(id=who, project_id=who, created_by=who) for who in ("owner", "other")])
        await db.flush()
        for who in ("owner", "other"):
            db.add(AuditSlice(id=who, task_id=who, slice_key="src", slice_type="source", title="Source"))
            db.add(AuditSastSignal(id=who, task_id=who, tool_name="review", rule_id="quality", severity="low",
                                   file_path="one.py", message="Review note"))
        await db.commit()
    finding = {"id": "review", "task_id": "owner", "title": "Note", "vulnerability_type": "other", "severity": "low"}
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


@pytest.mark.parametrize("version", [None, "1.0", "1.0.0"])
async def test_legacy_metadata_only_analysis_import(client, sessions, version):
    data = {"user": {"id": "owner"}, "instant_analyses": [{"id": "legacy", "language": "python", "issues_count": 2}]}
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
    insert_user = sa.text("INSERT INTO users (id, email, hashed_password) VALUES (:id, :email, 'unused')")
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
            assert conn.execute(sa.text("SELECT token_version FROM users")).scalars().all() == [0, 0]
        command.downgrade(config, previous)
        with engine.connect() as conn:
            assert MigrationContext.configure(conn).get_current_revision() == previous
            assert "token_version" not in {column["name"] for column in sa.inspect(conn).get_columns("users")}
            assert conn.scalar(sa.text("SELECT count(*) FROM users")) == 2
    finally:
        engine.dispose()
