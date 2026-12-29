"""End-to-end tests for #283: OWASP Top 10:2025 default rule set and smooth 2021 compatibility migration."""

from __future__ import annotations

import json

import httpx
import pytest
from app.api.deps import get_current_user
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.audit import AuditTask
from app.models.audit_rule import AuditRule, AuditRuleSet
from app.models.project import Project
from app.models.user import User
from app.services.init_templates import (
    LEGACY_OWASP_2021_NAME,
    OWASP_2021_NAME,
    OWASP_2025_NAME,
    init_templates_and_rules,
)
from app.services.llm.service import LLMService
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload


@pytest.fixture
async def db_session_factory(tmp_path):
    db_file = tmp_path / "owasp_2025_e2e.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.fixture
async def rules_http_client(db_session_factory):
    user = User(
        id="user-owasp-e2e",
        email="auditor@example.com",
        hashed_password="x",
        role="member",
        is_active=True,
    )
    async with db_session_factory() as db:
        db.add(user)
        await db.commit()

    async def override_get_db():
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, user
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


async def test_e2e_fresh_install_defaults_to_owasp_2025_and_keeps_2021(
    db_session_factory, rules_http_client
):
    """Fresh init exposes OWASP Top 10 (2025) as default via HTTP API and loads into LLMService."""
    client, _ = rules_http_client
    async with db_session_factory() as db:
        await init_templates_and_rules(db)

    # End-to-end HTTP list check
    resp = await client.get("/api/v1/rules")
    assert resp.status_code == 200
    payload = resp.json()
    items = payload["items"]
    by_name = {item["name"]: item for item in items}

    assert OWASP_2025_NAME in by_name
    assert OWASP_2021_NAME in by_name
    assert LEGACY_OWASP_2021_NAME not in by_name

    # Default rule set is ordered first and is OWASP Top 10 (2025)
    assert items[0]["name"] == OWASP_2025_NAME
    assert items[0]["is_default"] is True
    assert by_name[OWASP_2021_NAME]["is_default"] is False

    owasp_2025 = by_name[OWASP_2025_NAME]
    assert len(owasp_2025["rules"]) == 10
    rules_by_code = {r["rule_code"]: r for r in owasp_2025["rules"]}
    assert set(rules_by_code) == {f"A{i:02d}" for i in range(1, 11)}
    assert "SSRF" in rules_by_code["A01"]["custom_prompt"]
    assert rules_by_code["A02"]["name"] == "安全配置错误"
    assert rules_by_code["A03"]["name"] == "软件供应链失效"
    assert rules_by_code["A05"]["name"] == "注入攻击"
    assert rules_by_code["A10"]["name"] == "异常条件处理不当"
    assert all(
        r["reference_url"].startswith("https://top10.owasp.org/2025/") for r in owasp_2025["rules"]
    )

    # End-to-end LLMService rule resolution uses the 2025 rule set cleanly
    async with db_session_factory() as db:
        analyzer = await LLMService().prepare_code_analysis(
            db, rule_set_id=owasp_2025["id"], use_default_template=True
        )
    loaded_rules = analyzer.keywords["rules"]
    assert len(loaded_rules) == 10
    assert any(r["rule_code"] == "A03" and "供应链" in r["name"] for r in loaded_rules)
    assert any(r["rule_code"] == "A10" and "异常条件" in r["name"] for r in loaded_rules)


async def test_e2e_upgrade_from_legacy_owasp_2021_preserves_uuid_and_task_references(
    db_session_factory, rules_http_client
):
    """Existing DB with legacy 'OWASP Top 10' renames in place preserving UUID and promotes 2025 to default."""
    client, user = rules_http_client
    legacy_id = "legacy-owasp-2021-uuid"

    async with db_session_factory() as db:
        legacy_set = AuditRuleSet(
            id=legacy_id,
            name=LEGACY_OWASP_2021_NAME,
            description="基于 OWASP Top 10 2021 的安全审计规则集",
            language="all",
            rule_type="security",
            is_default=True,
            is_system=True,
            is_active=True,
            sort_order=0,
        )
        db.add(legacy_set)
        await db.flush()
        db.add(
            AuditRule(
                rule_set_id=legacy_id,
                rule_code="A10",
                name="服务端请求伪造(SSRF)",
                category="security",
                severity="high",
                reference_url="https://owasp.org/Top10/A10_2021-Server-Side_Request_Forgery_%28SSRF%29/",
                enabled=True,
            )
        )
        project = Project(
            id="proj-legacy-283",
            name="Legacy Project",
            owner_id=user.id,
            source_type="zip",
        )
        db.add(project)
        await db.flush()
        db.add(
            AuditTask(
                id="task-legacy-283",
                project_id=project.id,
                created_by=user.id,
                task_type="zip",
                status="completed",
                scan_config=json.dumps({"rule_set_id": legacy_id}),
            )
        )
        await db.commit()

    # Simulate application startup upgrade (twice to assert full idempotency)
    for _ in range(2):
        async with db_session_factory() as db:
            await init_templates_and_rules(db)

    # Historical rule_set_id still resolves via HTTP API and keeps its rules
    detail_resp = await client.get(f"/api/v1/rules/{legacy_id}")
    assert detail_resp.status_code == 200
    migrated_2021 = detail_resp.json()
    assert migrated_2021["id"] == legacy_id
    assert migrated_2021["name"] == OWASP_2021_NAME
    assert migrated_2021["is_default"] is False
    assert len(migrated_2021["rules"]) == 1
    assert migrated_2021["rules"][0]["rule_code"] == "A10"

    # Historical task scan_config still loads the migrated 2021 rule set through LLMService
    async with db_session_factory() as db:
        task = await db.get(AuditTask, "task-legacy-283")
        ref_id = json.loads(task.scan_config)["rule_set_id"]
        assert ref_id == legacy_id
        analyzer = await LLMService().prepare_code_analysis(db, rule_set_id=ref_id)
        assert [r["rule_code"] for r in analyzer.keywords["rules"]] == ["A10"]

        sets = (
            await db.scalars(
                select(AuditRuleSet)
                .options(selectinload(AuditRuleSet.rules))
                .where(AuditRuleSet.is_system.is_(True))
            )
        ).all()
    names = [s.name for s in sets]
    assert names.count(OWASP_2025_NAME) == 1
    assert names.count(OWASP_2021_NAME) == 1
    assert LEGACY_OWASP_2021_NAME not in names
    set_2025 = next(s for s in sets if s.name == OWASP_2025_NAME)
    assert set_2025.is_default is True
    assert len(set_2025.rules) == 10


async def test_e2e_upgrade_respects_existing_custom_default_rule_set(db_session_factory):
    """If a user already switched default to a custom rule set, upgrading does not override their default."""
    async with db_session_factory() as db:
        db.add(
            AuditRuleSet(
                id="legacy-non-default",
                name=LEGACY_OWASP_2021_NAME,
                language="all",
                rule_type="security",
                is_default=False,
                is_system=True,
                is_active=True,
            )
        )
        db.add(
            AuditRuleSet(
                id="custom-default",
                name="Corp Custom Baseline",
                language="all",
                rule_type="custom",
                is_default=True,
                is_system=False,
                is_active=True,
            )
        )
        await db.commit()

    async with db_session_factory() as db:
        await init_templates_and_rules(db)
        sets = {s.name: s for s in (await db.scalars(select(AuditRuleSet))).all()}

    assert sets["Corp Custom Baseline"].is_default is True
    assert sets[OWASP_2025_NAME].is_default is False
    assert sets[OWASP_2021_NAME].id == "legacy-non-default"
    assert sets[OWASP_2021_NAME].is_default is False
