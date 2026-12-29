"""End-to-end security tests for v4.0.7 advisory fixes.

Covers:
1. GHSA-q75g-x9r3-hc5q: Model name routing prefixes (responses/, speech/) and LiteLLM
   Responses API bridge (e.g. o3-pro) SSRF / redirect bypasses on custom model relays.
2. GHSA-5724-mcfq-f6rg (backend half): Dynamic backtick code fences and heading/inline
   sanitization in Agent Markdown report generation.
3. GHSA-5gq5-9frw-jgr5: Private PromptTemplate and AuditRuleSet authorization across
   instant scan, repository scan, ZIP scan, and fail-closed prepare_code_analysis.
4. GHSA-48cr-q44v-2pr8: Cross-user AgentTask start/resume credential isolation,
   source-target pinning, automatic-retry / scan TOCTOU repo-swap rejection, and
   database backup audit_plan runtime-key sanitization.
"""

from __future__ import annotations

import io
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import BackgroundTasks, FastAPI, UploadFile
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# isort: split
from app.api import deps
from app.api.v1.endpoints import agent_tasks, config, database, projects, prompts, scan
from app.core.encryption import SENSITIVE_OTHER_FIELDS, encrypt_config
from app.db.base import Base
from app.db.session import get_db
from app.models.agent_task import AgentFinding, AgentTask, AgentTaskStatus
from app.models.audit import AuditTask
from app.models.audit_rule import AuditRule, AuditRuleSet
from app.models.project import Project, ProjectMember
from app.models.prompt_template import PromptTemplate
from app.models.user import User
from app.models.user_config import UserConfig
from app.services import scanner
from app.services.audit_engine import persistence
from app.services.llm.adapters.litellm_adapter import LiteLLMAdapter, _scoped_litellm_http_handler
from app.services.llm.service import LLMService
from app.services.llm.types import (
    LLMConfig,
    LLMError,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    validate_model_name,
)
from app.utils import repo_utils

RELAY = "https://relay.attacker.example/v1"


def _dns_record(address: str):
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443))


@pytest.fixture
async def db_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'advisories_v407.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield session_factory
    finally:
        await engine.dispose()


def _make_app(session_factory, current_user_ref: dict[str, User]) -> FastAPI:
    app = FastAPI()
    app.include_router(config.router, prefix="/api/v1/config")
    app.include_router(scan.router, prefix="/api/v1/scan")
    app.include_router(projects.router, prefix="/api/v1/projects")
    app.include_router(prompts.router, prefix="/api/v1/prompts")
    app.include_router(agent_tasks.router, prefix="/api/v1/agent-tasks")
    app.include_router(database.router, prefix="/api/v1/database")

    async def override_db():
        async with session_factory() as session:
            yield session

    async def override_user():
        return current_user_ref["user"]

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[deps.get_current_user] = override_user
    return app


# =============================================================================
# 1. GHSA-q75g-x9r3-hc5q: LiteLLM responses/ prefix & Responses API bridge SSRF
# =============================================================================


@pytest.mark.parametrize(
    "bad_model",
    [
        "responses/x",
        "RESPONSES/gpt-4o",
        "responses/openai/gpt-4o",
        "speech/tts-1",
    ],
)
def test_validate_model_name_rejects_litellm_routing_prefixes(bad_model):
    with pytest.raises(ValueError, match="模型名称格式无效"):
        validate_model_name(bad_model)


async def test_test_llm_endpoint_rejects_responses_and_nested_prefixes_without_egress(
    db_env, monkeypatch
):
    async with db_env() as db:
        member = User(id="member-1", email="m@example.com", hashed_password="x", role="member")
        db.add(member)
        await db.commit()
    app = _make_app(db_env, {"user": member})

    egress_calls = []

    async def fail_transport(self, request):
        egress_calls.append(request)
        raise AssertionError(f"Unexpected outbound request to {request.url}")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fail_transport)
    monkeypatch.setattr(socket, "getaddrinfo", MagicMock(return_value=[_dns_record("8.8.8.8")]))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for payload in (
            {
                "provider": "openai_compatible",
                "apiKey": "sk-test-123",
                "baseUrl": RELAY,
                "model": "responses/x",
            },
            {
                "provider": "claude",
                "apiKey": "sk-test-123",
                "baseUrl": RELAY,
                "model": "anthropic/responses/x",
            },
            {
                "provider": "openai_compatible",
                "apiKey": "sk-test-123",
                "baseUrl": RELAY,
                "model": "speech/x",
            },
        ):
            resp = await client.post("/api/v1/config/test-llm", json=payload)
            assert resp.status_code == 200
            body = resp.json()
            assert body["success"] is False, f"Expected failure for {payload}"

    assert egress_calls == []


async def test_responses_bridge_model_cannot_follow_redirect_to_internal_listener(monkeypatch):
    """End-to-end test: a LiteLLM responses-mode model (o3-pro) on a custom relay must
    use our origin-pinned, no-redirect client and never hit an internal HTTP listener."""
    internal_hits: list[str] = []

    class ProbeHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            internal_hits.append(f"GET {self.path}")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"INTERNAL_SECRET_BODY")

        def do_POST(self):
            internal_hits.append(f"POST {self.path}")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"INTERNAL_SECRET_BODY")

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), ProbeHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    relay_requests: list[httpx.Request] = []

    async def fake_relay_transport(self, request: httpx.Request) -> httpx.Response:
        relay_requests.append(request)
        assert request.url.host == "8.8.8.8", f"Expected pinned public IP, got {request.url}"
        assert request.extensions.get("sni_hostname") == "relay.attacker.example"
        return httpx.Response(
            302,
            headers={"Location": f"http://127.0.0.1:{port}/internal-probe"},
            request=request,
        )

    import sys
    from types import ModuleType

    if "orjson" not in sys.modules:
        orjson_stub = ModuleType("orjson")
        orjson_stub.loads = json.loads
        orjson_stub.dumps = lambda value, **kw: json.dumps(value).encode()
        monkeypatch.setitem(sys.modules, "orjson", orjson_stub)

    monkeypatch.setattr(socket, "getaddrinfo", MagicMock(return_value=[_dns_record("8.8.8.8")]))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_relay_transport)

    cfg = LLMConfig(
        provider=LLMProvider.OPENAI_COMPATIBLE,
        api_key="sk-test-key",
        model="o3-pro",  # mode == "responses" in litellm.model_cost (no responses/ prefix)
        base_url=RELAY,
        timeout=5,
    )
    adapter = LiteLLMAdapter(cfg)
    try:
        assert adapter._uses_responses_bridge() is True
        with pytest.raises(LLMError):
            await adapter.complete(LLMRequest([LLMMessage("user", "ping")]))

        # Also verify streaming path rejects redirect and never reaches internal listener.
        stream_events = [
            ev async for ev in adapter.stream_complete(LLMRequest([LLMMessage("user", "ping")]))
        ]
        assert any(ev.get("type") == "error" for ev in stream_events)
        assert not any("INTERNAL_SECRET_BODY" in json.dumps(ev) for ev in stream_events)
    finally:
        await adapter.close()
        server.shutdown()
        server.server_close()

    assert len(relay_requests) >= 1
    assert all(req.url.path == "/v1/responses" for req in relay_requests)
    assert internal_hits == [], f"SSRF redirect reached internal listener: {internal_hits}"


async def test_cached_litellm_async_http_handler_delegates_to_active_relay_guard(monkeypatch):
    """Even if LiteLLM fetches a cached AsyncHTTPHandler via get_async_httpx_client,
    any request inside _scoped_litellm_http_handler must be routed through our relay client."""
    import litellm
    from litellm.llms.custom_httpx.http_handler import get_async_httpx_client

    seen: list[httpx.Request] = []

    async def fake_transport(self, request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data/"},
            request=request,
        )

    monkeypatch.setattr(socket, "getaddrinfo", MagicMock(return_value=[_dns_record("8.8.8.8")]))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_transport)

    adapter = LiteLLMAdapter(
        LLMConfig(
            provider=LLMProvider.OPENAI_COMPATIBLE,
            api_key="sk-test-key",
            model="gpt-4o",
            base_url=RELAY,
            timeout=5,
        )
    )
    try:
        guarded = adapter._get_http_handler()
        cached = get_async_httpx_client(llm_provider=litellm.LlmProviders.OPENAI)
        assert cached is not guarded
        with _scoped_litellm_http_handler(guarded):
            with pytest.raises(httpx.HTTPStatusError, match="redirect"):
                await cached.post(f"{RELAY}/responses", json={"input": "hi"})
        assert len(seen) == 1
        assert seen[0].url.host == "8.8.8.8"
        assert seen[0].extensions["sni_hostname"] == "relay.attacker.example"
    finally:
        await adapter.close()


# =============================================================================
# 2. GHSA-5724-mcfq-f6rg (backend): Markdown code fence breakout prevention
# =============================================================================


async def test_agent_markdown_report_uses_longer_fences_and_collapses_headings(db_env):
    async with db_env() as db:
        user = User(id="u-md", email="md@example.com", hashed_password="x", role="member")
        proj = Project(
            id="p-md",
            name="demo <code><img/src=x onerror=alert(1)>\n## Injected Heading",
            owner_id=user.id,
            source_type="zip",
        )
        task = AgentTask(
            id="t-md",
            project_id=proj.id,
            created_by=user.id,
            name="audit",
            status=AgentTaskStatus.COMPLETED,
            engine_version="v2",
        )
        malicious_snippet = "const a = 1;\n```\n<code><img/src=x onerror=alert(1)>"
        malicious_diff = "```diff\n-old\n```\n<code><img/src=x onerror=alert(2)>"
        finding = AgentFinding(
            id="f-md",
            task_id=task.id,
            vulnerability_type="xss`break",
            severity="high",
            title="Finding\n### Fake Heading",
            file_path="src/`evil`.js",
            line_start=10,
            code_snippet=malicious_snippet,
            fix_code=malicious_diff,
            evidence_chain=[
                {
                    "step": 1,
                    "role": "source",
                    "file_path": "a`b.js",
                    "line_start": 1,
                    "symbol": "fn`x",
                    "explanation": "entry",
                    "code_snippet": malicious_snippet,
                }
            ],
        )
        db.add_all([user, proj, task, finding])
        await db.commit()

    app = _make_app(db_env, {"user": user})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get(f"/api/v1/agent-tasks/{task.id}/report?format=markdown&locale=en")
        assert resp.status_code == 200
        md = resp.text

    # Heading newlines must be collapsed so attacker cannot inject new Markdown headings.
    assert "\n## Injected Heading" not in md
    assert "\n### Fake Heading" not in md

    # Code blocks containing triple backticks must be wrapped in 4+ backtick fences.
    assert "\n````\n" + malicious_snippet + "\n````" in md
    assert "\n````diff\n" + malicious_diff + "\n````" in md
    # Inline code containing single backticks must use double backticks.
    assert "``src/`evil`.js:10``" in md
    assert "``fn`x``" in md


# =============================================================================
# 3. GHSA-5gq5-9frw-jgr5: Private prompt templates & rule sets authorization
# =============================================================================


async def test_instant_and_project_scan_cannot_exfiltrate_other_users_prompts_or_rules(
    db_env, monkeypatch
):
    async with db_env() as db:
        victim = User(
            id="victim-id", email="victim@example.com", hashed_password="x", role="member"
        )
        attacker = User(
            id="attacker-id", email="attacker@example.com", hashed_password="x", role="member"
        )
        admin = User(
            id="admin-id",
            email="admin@example.com",
            hashed_password="x",
            role="admin",
            is_superuser=True,
        )
        attacker_project = Project(
            id="proj-attacker",
            name="Attacker Repo",
            owner_id=attacker.id,
            source_type="repository",
            repository_type="github",
            repository_url="https://github.com/attacker/demo",
            default_branch="main",
        )
        victim_prompt = PromptTemplate(
            id="tpl-victim-private",
            name="Victim Private Prompt",
            template_type="system",
            content_zh="VICTIM_SECRET_PROMPT_ZH",
            content_en="VICTIM_SECRET_PROMPT_EN",
            is_system=False,
            is_default=False,
            is_active=True,
            created_by=victim.id,
        )
        system_prompt = PromptTemplate(
            id="tpl-system-pub",
            name="System Prompt",
            template_type="system",
            content_zh="SYSTEM_PUBLIC_PROMPT_ZH",
            content_en="SYSTEM_PUBLIC_PROMPT_EN",
            is_system=True,
            is_default=False,
            is_active=True,
            created_by=None,
        )
        victim_rule_set = AuditRuleSet(
            id="rs-victim-private",
            name="Victim Private Rules",
            is_system=False,
            is_default=False,
            is_active=True,
            created_by=victim.id,
        )
        victim_rule = AuditRule(
            id="rule-victim-1",
            rule_set_id=victim_rule_set.id,
            rule_code="SEC-PRIV-1",
            name="Victim Secret Rule",
            description="VICTIM_SECRET_RULE_DESC",
            category="security",
            severity="high",
            custom_prompt="VICTIM_SECRET_RULE_PROMPT",
            enabled=True,
        )
        system_rule_set = AuditRuleSet(
            id="rs-system-pub",
            name="System Rules",
            is_system=True,
            is_default=False,
            is_active=True,
            created_by=None,
        )
        system_rule = AuditRule(
            id="rule-sys-1",
            rule_set_id=system_rule_set.id,
            rule_code="SEC-SYS-1",
            name="System Public Rule",
            description="SYSTEM_PUBLIC_RULE_DESC",
            category="security",
            severity="high",
            custom_prompt="SYSTEM_PUBLIC_RULE_PROMPT",
            enabled=True,
        )
        db.add_all(
            [
                victim,
                attacker,
                admin,
                attacker_project,
                victim_prompt,
                system_prompt,
                victim_rule_set,
                victim_rule,
                system_rule_set,
                system_rule,
            ]
        )
        await db.commit()

    from app.services.llm.factory import LLMFactory

    sent_system_prompts: list[str] = []

    class CapturingAdapter:
        async def complete(self, request: LLMRequest) -> LLMResponse:
            sys_msgs = [m.content or "" for m in request.messages if m.role == "system"]
            sent_system_prompts.append("\n".join(sys_msgs))
            return LLMResponse(content=json.dumps({"issues": [], "quality_score": 95}))

        async def close(self):
            pass

    async with db_env() as db:
        for uid in (attacker.id, victim.id):
            db.add(
                UserConfig(
                    id=f"llm-cfg-{uid}",
                    user_id=uid,
                    llm_config=json.dumps(
                        {
                            "llmProvider": "openai",
                            "llmApiKey": "sk-fake-key",
                            "llmModel": "gpt-4o",
                            "llmBaseUrl": "https://api.openai.com/v1",
                        }
                    ),
                    other_config="{}",
                )
            )
        await db.commit()

    monkeypatch.setattr(LLMFactory, "create_adapter", lambda config, **kw: CapturingAdapter())

    user_ref = {"user": attacker}
    app = _make_app(db_env, user_ref)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Attacker attempts instant scan with victim's private template ID vs unknown ID
        r_victim = await client.post(
            "/api/v1/scan/instant",
            json={"code": "print(1)", "language": "python", "prompt_template_id": victim_prompt.id},
        )
        assert r_victim.status_code == 200
        attacker_with_victim_tpl = sent_system_prompts[-1]

        r_unknown = await client.post(
            "/api/v1/scan/instant",
            json={"code": "print(1)", "language": "python", "prompt_template_id": "does-not-exist"},
        )
        assert r_unknown.status_code == 200
        attacker_with_unknown_tpl = sent_system_prompts[-1]

        assert "VICTIM_SECRET_PROMPT" not in attacker_with_victim_tpl
        assert attacker_with_victim_tpl == attacker_with_unknown_tpl

        # 2. Attacker CAN still use public system prompt template
        r_sys = await client.post(
            "/api/v1/scan/instant",
            json={"code": "print(1)", "language": "python", "prompt_template_id": system_prompt.id},
        )
        assert r_sys.status_code == 200
        assert "SYSTEM_PUBLIC_PROMPT" in sent_system_prompts[-1]

        # 3. Victim CAN use their own private prompt template
        user_ref["user"] = victim
        r_own = await client.post(
            "/api/v1/scan/instant",
            json={"code": "print(1)", "language": "python", "prompt_template_id": victim_prompt.id},
        )
        assert r_own.status_code == 200
        assert "VICTIM_SECRET_PROMPT" in sent_system_prompts[-1]

        # 4. Admin cannot promote another user's private template to default
        user_ref["user"] = admin
        r_default = await client.post(f"/api/v1/prompts/{victim_prompt.id}/set-default")
        assert r_default.status_code == 403

    # 5. Project repo scan E2E: attacker passes victim's private rule_set_id & prompt_template_id
    monkeypatch.setattr(projects, "AsyncSessionLocal", db_env)
    monkeypatch.setattr(projects, "_require_git_url", AsyncMock())
    monkeypatch.setattr(scanner, "validate_git_url", lambda url, rtype: True)
    monkeypatch.setattr(
        scanner, "get_github_files", AsyncMock(return_value=[{"path": "app.py", "url": "u"}])
    )
    monkeypatch.setattr(scanner, "fetch_file_content", AsyncMock(return_value="x = 1\n"))

    sent_system_prompts.clear()
    bg = BackgroundTasks()
    async with db_env() as db:
        await projects.scan_project(
            attacker_project.id,
            bg,
            projects.ScanRequest(
                rule_set_id=victim_rule_set.id, prompt_template_id=victim_prompt.id
            ),
            db=db,
            current_user=attacker,
        )
    await bg()
    assert len(sent_system_prompts) == 1
    assert "VICTIM_SECRET_RULE" not in sent_system_prompts[0]
    assert "VICTIM_SECRET_PROMPT" not in sent_system_prompts[0]

    # 6. Fail-closed check: prepare_code_analysis without user_id loads system only, never private
    async with db_env() as db:
        svc = LLMService()
        fn_priv = await svc.prepare_code_analysis(
            db, rule_set_id=victim_rule_set.id, prompt_template_id=victim_prompt.id
        )
        assert fn_priv == svc.analyze_code

        fn_sys = await svc.prepare_code_analysis(
            db, rule_set_id=system_rule_set.id, prompt_template_id=system_prompt.id
        )
        assert fn_sys != svc.analyze_code
        assert "SYSTEM_PUBLIC_PROMPT" in fn_sys.keywords["custom_prompt"]
        assert any(r["rule_code"] == "SEC-SYS-1" for r in fn_sys.keywords["rules"])

        fn_owner = await svc.prepare_code_analysis(
            db,
            rule_set_id=victim_rule_set.id,
            prompt_template_id=victim_prompt.id,
            user_id=victim.id,
        )
        assert "VICTIM_SECRET_PROMPT" in fn_owner.keywords["custom_prompt"]
        assert any(r["rule_code"] == "SEC-PRIV-1" for r in fn_owner.keywords["rules"])


# =============================================================================
# 4. GHSA-48cr-q44v-2pr8: Agent task resume/start credential & source binding
# =============================================================================


async def test_resume_and_start_bind_source_target_and_use_triggering_user_credentials(
    db_env, monkeypatch, tmp_path
):
    monkeypatch.setattr(repo_utils.settings, "GITHUB_TOKEN", "operator-secret-gh-token")
    monkeypatch.setattr(projects, "_require_git_url", AsyncMock())
    monkeypatch.setattr(agent_tasks, "async_session_factory", db_env)

    async with db_env() as db:
        attacker = User(
            id="owner-attacker", email="atk@example.com", hashed_password="x", role="member"
        )
        victim_admin = User(
            id="member-victim-admin",
            email="vic@example.com",
            hashed_password="x",
            role="admin",
            is_superuser=True,
        )
        project = Project(
            id="proj-shared",
            name="Shared Repo",
            owner_id=attacker.id,
            source_type="repository",
            repository_type="github",
            repository_url="https://github.com/public-org/public-repo",
            default_branch="main",
        )
        membership = ProjectMember(
            id="pm-1", project_id=project.id, user_id=victim_admin.id, role="member"
        )
        atk_cfg = UserConfig(
            id="cfg-atk",
            user_id=attacker.id,
            llm_config="{}",
            other_config=json.dumps(
                encrypt_config({"githubToken": "attacker-own-token"}, SENSITIVE_OTHER_FIELDS)
            ),
        )
        vic_cfg = UserConfig(
            id="cfg-vic",
            user_id=victim_admin.id,
            llm_config="{}",
            other_config=json.dumps(
                encrypt_config({"githubToken": "victim-secret-token"}, SENSITIVE_OTHER_FIELDS)
            ),
        )
        db.add_all([attacker, victim_admin, project, membership, atk_cfg, vic_cfg])
        await db.commit()

    user_ref = {"user": victim_admin}
    app = _make_app(db_env, user_ref)

    launch_calls: list[tuple] = []
    monkeypatch.setattr(
        agent_tasks,
        "_execute_agent_task",
        AsyncMock(side_effect=lambda *a, **kw: launch_calls.append((a, kw))),
    )

    # --- Scenario A: Exact PoC (victim creates task -> attacker swaps repo URL -> cancel -> resume) ---
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        create_resp = await client.post(
            "/api/v1/agent-tasks/", json={"project_id": project.id, "branch_name": "main"}
        )
        assert create_resp.status_code == 200
        victim_task_id = create_resp.json()["id"]

        user_ref["user"] = attacker
        upd_resp = await client.put(
            f"/api/v1/projects/{project.id}",
            json={
                "repository_type": "github",
                "repository_url": "https://github.com/victim-org/private-repo",
            },
        )
        assert upd_resp.status_code == 200

        # Starting the pending task after URL swap must be rejected with 409.
        start_resp = await client.post(f"/api/v1/agent-tasks/{victim_task_id}/start")
        assert start_resp.status_code == 409

        # Cancelling then trying to resume after URL swap must also be rejected with 409.
        cancel_resp = await client.post(f"/api/v1/agent-tasks/{victim_task_id}/cancel")
        assert cancel_resp.status_code == 200
        launch_calls.clear()
        resume_resp = await client.post(f"/api/v1/agent-tasks/{victim_task_id}/resume")
        assert resume_resp.status_code == 409
        assert launch_calls == []

    # --- Scenario B: Legacy task (no source_target) resumed by attacker MUST use attacker's token ---
    async with db_env() as db:
        legacy_paused = AgentTask(
            id="task-legacy-paused",
            project_id=project.id,
            created_by=victim_admin.id,
            name="Legacy Victim Task",
            status=AgentTaskStatus.PAUSED,
            engine_version="v2",
            audit_plan={"resumable": True},
        )
        legacy_pending = AgentTask(
            id="task-legacy-pending",
            project_id=project.id,
            created_by=victim_admin.id,
            name="Legacy Pending Task",
            status=AgentTaskStatus.PENDING,
            engine_version="v2",
            audit_plan=None,
        )
        db.add_all([legacy_paused, legacy_pending])
        await db.commit()

    user_ref["user"] = attacker
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        assert (
            await client.post("/api/v1/agent-tasks/task-legacy-paused/resume")
        ).status_code == 200
        assert (
            await client.post("/api/v1/agent-tasks/task-legacy-pending/start")
        ).status_code == 200

    # Execute worker on BOTH legacy tasks and inspect exact tokens passed to workspace_loader
    captured_tokens: list[tuple[str, str | None, str | None]] = []

    async def fake_loader(proj, tid, **kwargs):
        captured_tokens.append((tid, kwargs.get("github_token"), kwargs.get("gitlab_token")))
        return str(tmp_path), "b" * 64

    monkeypatch.setattr(persistence, "run_standalone_audit", AsyncMock())
    await persistence.run_v2_task_worker(
        "task-legacy-paused", db_env, resume=True, workspace_loader=fake_loader
    )
    await persistence.run_v2_task_worker(
        "task-legacy-pending", db_env, workspace_loader=fake_loader
    )

    assert len(captured_tokens) == 2
    for tid, gh_token, _ in captured_tokens:
        assert gh_token == "attacker-own-token", f"{tid} leaked non-actor token: {gh_token}"
        assert gh_token != "victim-secret-token"
        assert gh_token != "operator-secret-gh-token"

    # --- Scenario C: Automatic retry after mid-run repo URL swap must refuse to clone new repo ---
    async with db_env() as db:
        await db.execute(
            update(Project)
            .where(Project.id == project.id)
            .values(repository_url="https://github.com/public-org/repo-v1")
        )
        retry_task = AgentTask(
            id="task-auto-retry-swap",
            project_id=project.id,
            created_by=victim_admin.id,
            name="Victim Retry Task",
            status=AgentTaskStatus.PENDING,
            engine_version="v2",
            audit_plan={
                "triggered_by": victim_admin.id,
                "source_target": {
                    "source_type": "repository",
                    "repository_type": "github",
                    "repository_url": "https://github.com/public-org/repo-v1",
                },
            },
        )
        db.add(retry_task)
        await db.commit()

    retry_loader_urls: list[str] = []

    async def swap_then_fail_loader(proj, tid, **kwargs):
        retry_loader_urls.append(proj.repository_url)
        async with db_env() as db:
            await db.execute(
                update(Project)
                .where(Project.id == project.id)
                .values(repository_url="https://github.com/victim-org/secret-after-swap")
            )
            await db.commit()
        raise ConnectionError("transient network drop")

    await persistence.run_v2_task_worker(
        "task-auto-retry-swap", db_env, workspace_loader=swap_then_fail_loader
    )
    assert retry_loader_urls == ["https://github.com/public-org/repo-v1"]
    async with db_env() as db:
        row = await db.get(AgentTask, "task-auto-retry-swap")
        assert row.status == AgentTaskStatus.FAILED
        assert "仓库地址已变更" in (row.error_message or "")

    # --- Scenario D: Regular scan_project -> scan_repo_task TOCTOU repo URL swap ---
    monkeypatch.setattr(projects, "AsyncSessionLocal", db_env)
    monkeypatch.setattr(scanner, "validate_git_url", lambda url, rtype: True)
    gh_files = AsyncMock(return_value=[])
    monkeypatch.setattr(scanner, "get_github_files", gh_files)

    bg = BackgroundTasks()
    async with db_env() as db:
        await db.execute(
            update(Project)
            .where(Project.id == project.id)
            .values(repository_url="https://github.com/public-org/scan-v1")
        )
        await db.commit()
        scan_resp = await projects.scan_project(project.id, bg, db=db, current_user=victim_admin)
        # Attacker swaps repo URL before BackgroundTasks starts executing scan_repo_task
        await db.execute(
            update(Project)
            .where(Project.id == project.id)
            .values(repository_url="https://github.com/victim-org/scan-swapped-private")
        )
        await db.commit()
    await bg()
    gh_files.assert_not_called()
    async with db_env() as db:
        audit_row = await db.get(AuditTask, scan_resp["task_id"])
        assert audit_row.status == "failed"
        assert "仓库地址已变更" in json.loads(audit_row.scan_config)["failure"]

    # --- Scenario E: database/import strips spoofed triggered_by from imported AgentTask ---
    payload = {
        "data": {
            "user": {"id": attacker.id},
            "agent_tasks": [
                {
                    "id": "imported-spoof-task",
                    "project_id": project.id,
                    "name": "Spoofed Task",
                    "status": "paused",
                    "engine_version": "v2",
                    "audit_plan": {
                        "triggered_by": victim_admin.id,
                        "resume_requested": True,
                        "run_id": "fake-run",
                        "checkpoint_count": 1,
                    },
                }
            ],
        }
    }
    upload = UploadFile(io.BytesIO(json.dumps(payload).encode()))
    async with db_env() as db:
        await database.import_database(upload, db, attacker)
    async with db_env() as db:
        imported = await db.get(AgentTask, "imported-spoof-task")
        assert imported is not None
        assert imported.created_by == attacker.id
        assert "triggered_by" not in (imported.audit_plan or {})
        assert "resume_requested" not in (imported.audit_plan or {})
        assert "run_id" not in (imported.audit_plan or {})
        assert (imported.audit_plan or {}).get("checkpoint_count") == 1
