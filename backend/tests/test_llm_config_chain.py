"""Configuration contracts from saved user settings to the outgoing provider request."""

import asyncio
import json
import socket
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from app.api.v1.endpoints import config as api
from app.core.config import Settings, settings
from app.core.encryption import SENSITIVE_LLM_FIELDS
from app.models.user_config import UserConfig
from app.services.audit_engine import persistence
from app.services.audit_engine.tools.registry import AuditToolContext, build_tools_for_role
from app.services.llm.adapters import LiteLLMAdapter
from app.services.llm.base_adapter import model_http_client
from app.services.llm.factory import NATIVE_ONLY_PROVIDERS, LLMFactory
from app.services.llm.service import LLMService
from app.services.llm.types import (
    DEFAULT_BASE_URLS,
    DEFAULT_MODELS,
    LLMConfig,
    LLMError,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    trusted_model_endpoint,
    validate_outbound_endpoint_ip,
)
from audit_engine.test_api_v2 import api_env  # noqa: F401 - pytest fixture
from fastapi import FastAPI
from pydantic import ValidationError

RELAY = "https://relay.example.com/v1"
USER = SimpleNamespace(id="member")


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    for name in type(settings).model_fields:
        if name.endswith("_API_KEY"):
            monkeypatch.setattr(settings, name, None)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)
    for name, value in {
        "LLM_PROVIDER": "openai",
        "LLM_MODEL": None,
        "LLM_BASE_URL": None,
        "OPENAI_BASE_URL": None,
        "LLM_REASONING_EFFORT": None,
        "LLM_TOP_P": None,
        "MODEL_ALLOWED_ENDPOINTS": "",
        "ALLOW_CUSTOM_MODEL_ENDPOINTS": True,
    }.items():
        monkeypatch.setattr(settings, name, value)


def db_with(row=None):
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.scalar_one_or_none.return_value = row
    return db


def resolve(**saved):
    return LLMService({"llmConfig": saved}).config


def dns_record(ip):
    return (socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))


async def test_catalog_matches_factory():
    providers = (await api.get_llm_providers())["providers"]
    assert len(providers) == 20
    assert {p["id"] for p in providers} == set(LLMFactory.get_supported_providers())
    assert "kimi-k2.5" in next(p["models"] for p in providers if p["id"] == "moonshot")
    for row in providers:
        provider = LLMProvider(row["id"])
        assert row["category"] in {"international", "aggregator", "china", "local", "custom"}
        assert row["name"] and row["defaultModel"] == DEFAULT_MODELS[provider]
        assert row["defaultModel"] in row["models"]
        assert row["defaultBaseUrl"] == DEFAULT_BASE_URLS[provider]
        assert row["requiresApiKey"] == (provider != LLMProvider.OLLAMA)
        assert row["requiresBaseUrl"] == (
            provider in {LLMProvider.AZURE, LLMProvider.OPENAI_COMPATIBLE}
        )
        adapter = LLMFactory.create_adapter(resolve(llmProvider=row["id"]))
        assert isinstance(adapter, LiteLLMAdapter) == (row["adapter"] == "litellm")
        assert row["supportsReasoningEffort"] == (provider not in NATIVE_ONLY_PROVIDERS)


@pytest.mark.parametrize(
    ("env", "saved", "override", "expected"),
    [
        ("", {}, {}, None),
        ("0.95", {"llmTopP": ""}, {}, 0.95),
        ("0.95", {"llmTopP": None}, {}, 0.95),
        ("0.5", {"llmTopP": 0.95}, {}, 0.95),
        ("0.5", {"llmTopP": 0.7}, {"topP": 0.95}, 0.95),
        ("0.95", {"llmTopP": 0.7}, {"topP": None}, 0.95),
        ("", {"llmTopP": 0.95}, {"topP": ""}, None),
    ],
)
async def test_moonshot_connection_top_p(monkeypatch, env, saved, override, expected):
    monkeypatch.setenv("LLM_TOP_P", env)
    monkeypatch.setattr(
        settings, "LLM_TOP_P", Settings(SECRET_KEY=settings.SECRET_KEY, _env_file=None).LLM_TOP_P
    )
    assert api.get_default_config()["llmConfig"]["llmTopP"] == (float(env) if env else None)
    row = SimpleNamespace(
        id="config",
        user_id=USER.id,
        created_at=None,
        updated_at=None,
        llm_config=json.dumps({"llmProvider": "moonshot", **saved}),
        other_config=None,
    )
    assert (await api.get_my_config(db_with(row), USER)).llmConfig["llmTopP"] == resolve(
        **saved
    ).top_p
    payloads = []

    async def send(_, request):
        payloads.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 1,
                "model": "kimi-k2.5",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Hello"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    result = await api.test_llm_connection(
        api.LLMTestRequest(
            provider="moonshot",
            model="kimi-k2.5",
            apiKey="test-key",
            **override,
        ),
        db_with(row),
        USER,
    )
    assert result.success, result.message
    (payload,) = payloads
    assert payload["model"] == "kimi-k2.5"
    if expected is None:
        assert "top_p" not in payload
    else:
        assert payload["top_p"] == expected


def test_litellm_top_p_request_override_and_claude_exclusion():
    config = LLMConfig(LLMProvider.MOONSHOT, "key", "kimi-k2.5")
    assert "top_p" not in LiteLLMAdapter(config)._request_kwargs(LLMRequest([]))
    request = LLMRequest([], top_p=0.95)
    assert LiteLLMAdapter(replace(config, top_p=0.5))._request_kwargs(request)["top_p"] == 0.95
    claude = LiteLLMAdapter(resolve(llmProvider="claude", llmTopP=0.5))
    assert "top_p" not in claude._request_kwargs(request)


@pytest.mark.parametrize(
    ("provider", "reply"),
    [
        ("baidu", {"result": "ok"}),
        ("doubao", {"choices": [{"message": {"content": "ok"}}]}),
        ("minimax", {"choices": [{"message": {"content": "ok"}}], "base_resp": {"status_code": 0}}),
    ],
)
@pytest.mark.parametrize(
    ("configured", "requested", "expected"),
    [
        (None, None, None),
        (0.95, None, 0.95),
        (0.5, 0.95, 0.95),
    ],
)
async def test_native_top_p_payload(provider, reply, configured, requested, expected):
    adapter = LLMFactory.create_adapter(
        resolve(llmProvider=provider, llmApiKey="key:secret", llmTopP=configured), use_cache=False
    )
    payloads = []

    def respond(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "test-token"})
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=reply)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter._client = client
        request = LLMRequest([LLMMessage("user", "hello")], top_p=requested)
        assert (await adapter.complete(request)).content == "ok"
    (payload,) = payloads
    if expected is None:
        assert "top_p" not in payload
    else:
        assert payload["top_p"] == expected


@pytest.mark.parametrize("value", [-0.01, 1.01])
def test_out_of_range_top_p_rejected(value):
    with pytest.raises(ValidationError):
        api.LLMConfigSchema(llmTopP=value)
    with pytest.raises(ValidationError):
        api.LLMTestRequest(provider="moonshot", topP=value)


async def test_top_p_partial_save_and_clear(api_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "LLM_TOP_P", 1.0)
    owner = api_env["owner"]
    async with api_env["session_factory"]() as db:

        async def update(**values):
            result = await api.update_my_config(
                api.UserConfigRequest(llmConfig=api.LLMConfigSchema(**values)), db, owner
            )
            return result.llmConfig["llmTopP"]

        assert await update(llmTopP=0) == 0
        assert await update(llmMaxTokens=256) == 0
        assert await update(llmTopP="") == 1.0
        monkeypatch.setattr(settings, "LLM_TOP_P", None)
        assert (await api.get_my_config(db, owner)).llmConfig["llmTopP"] is None


@pytest.mark.parametrize("name", [p.value for p in LLMProvider] + ["custom"])
async def test_connection_endpoint_uses_effective_provider(name, monkeypatch):
    provider = LLMService._parse_provider(name)
    base = RELAY if provider in {LLMProvider.AZURE, LLMProvider.OPENAI_COMPATIBLE} else None
    adapter = LLMFactory.create_adapter(resolve(llmProvider=name, llmBaseUrl=base))

    async def complete(self, request):
        assert self.config.provider == provider
        assert self.config.api_key == "user-value"
        assert self.config.model == DEFAULT_MODELS[provider]
        assert self.config.reasoning_effort == request.reasoning_effort == "none"
        assert self.config.custom_headers == request.custom_headers == {"X-Test": "yes"}
        return LLMResponse("Hello")

    monkeypatch.setattr(type(adapter), "complete", complete)
    result = await api.test_llm_connection(
        api.LLMTestRequest(
            provider=name,
            baseUrl=base,
            apiKey="user-value",
            reasoningEffort="none",
            customHeaders='{"X-Test":"yes"}',
        ),
        db_with(),
        USER,
    )
    assert result.success, result.message
    assert result.debug["adapter_type"] == type(adapter).__name__


async def test_unknown_provider_and_isolated_connection_failure(monkeypatch):
    result = await api.test_llm_connection(api.LLMTestRequest(provider="missing"), db_with(), USER)
    assert not result.success and result.debug["error_type"] == "unsupported_provider"
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "private-operator-key")
    monkeypatch.setattr(settings, "LLM_API_KEY", "other-private-key")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [dns_record("8.8.8.8")])
    send = AsyncMock()
    monkeypatch.setattr(LiteLLMAdapter, "_send_request", send)
    result = await api.test_llm_connection(
        api.LLMTestRequest(provider="openai", baseUrl=RELAY), db_with(), USER
    )
    assert not result.success and "API Key" in result.message
    assert "private" not in result.model_dump_json()
    send.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "category", "reason"),
    [
        (401, "auth_invalid_key", "API key expired."),
        (402, "insufficient_balance", "Account credit depleted."),
        (403, "permission_denied", "Access to this model is disabled."),
        (429, "rate_limit", "Request limit exceeded."),
    ],
)
async def test_connection_error_uses_status_and_sanitizes_upstream_detail(
    monkeypatch, capsys, status, category, reason
):
    key = "opaque-test-credential"
    detail = (
        f"litellm.AuthenticationError: AuthenticationError: OpenAIException - {reason} "
        f"{key} sk-or-v1-another-secret Bearer second-secret " + "extra " * 50
    )
    error = LLMError(f"Request failed for {key}", status_code=status, api_response=detail)
    monkeypatch.setattr(LiteLLMAdapter, "complete", AsyncMock(side_effect=error))
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/config")
    app.dependency_overrides[api.get_db] = lambda: db_with()
    app.dependency_overrides[api.deps.get_current_user] = lambda: USER
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/config/test-llm", json={"provider": "openrouter", "apiKey": key}
        )

    assert response.status_code == 200
    result = response.json()
    assert not result["success"] and result["debug"]["error_category"] == category
    assert result["debug"]["status_code"] == status
    upstream = result["debug"]["api_response"]
    assert upstream.startswith(reason) and len(upstream) <= 160
    assert f"（上游返回: {upstream}）" in result["message"]
    output = response.text + capsys.readouterr().out
    assert all(
        value not in output for value in (key, "another-secret", "second-secret", "OpenAIException")
    )


@pytest.mark.parametrize(
    ("status", "reason", "effective_status", "category"),
    [
        (401, "User not found.", 401, "authentication"),
        (402, "Account credit depleted.", 402, "quota_exceeded"),
        (403, "This model is unavailable for your account.", 403, "permission_denied"),
        (429, "Rate limit exceeded.", 429, "rate_limit"),
        (429, "Insufficient quota.", 402, "quota_exceeded"),
    ],
)
async def test_litellm_keeps_provider_reason_in_probe_and_stream(
    monkeypatch, status, reason, effective_status, category
):
    async def reject(_, request):
        return httpx.Response(
            status,
            request=request,
            headers={"retry-after-ms": "1"},
            json={"error": {"message": reason, "code": status}},
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject)
    adapter = LiteLLMAdapter(resolve(llmProvider="openrouter", llmApiKey="user-key"))
    request = LLMRequest([LLMMessage("user", "hello")])
    try:
        with pytest.raises(LLMError) as exc:
            await adapter.complete(request)
        assert exc.value.status_code == effective_status and reason in exc.value.api_response
        (frame,) = [chunk async for chunk in adapter.stream_complete(request)]
        assert (frame["type"], frame["status_code"], frame["error_type"]) == (
            "error",
            effective_status,
            category,
        )
        assert reason in frame["api_response"]
    finally:
        await adapter.close()


@pytest.mark.parametrize(
    "provider",
    [
        "openai",
        "openai_compatible",
        "openrouter",
        "groq",
        "siliconflow",
        "together",
        "fireworks",
        "azure",
    ],
)
async def test_relay_wire_preserves_full_slug_and_headers(provider, monkeypatch):
    cfg = resolve(
        llmProvider=provider,
        llmBaseUrl=RELAY,
        llmApiKey="user-key",
        llmModel="openai/gpt-oss-120b",
        llmCustomHeaders={"X-Relay": "tenant"},
    )
    adapter = LiteLLMAdapter(cfg)
    assert adapter._request_kwargs(LLMRequest([]))["extra_headers"] == {"X-Relay": "tenant"}
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [dns_record("8.8.8.8")])
    captured = []

    async def send(_, request):
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "id": "1",
                "object": "chat.completion",
                "created": 1,
                "model": cfg.model,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "hello"},
                    }
                ],
            },
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    try:
        assert (
            await adapter.complete(LLMRequest([LLMMessage("user", "hello")]))
        ).content == "hello"
        assert adapter._request_client().default_headers["X-Relay"] == "tenant"
    finally:
        await adapter.close()
    (request,) = captured
    assert request.url.host == "8.8.8.8" and request.url.path == "/v1/chat/completions"
    assert request.extensions["sni_hostname"] == request.headers["host"] == "relay.example.com"
    assert (
        request.headers["authorization"] == "Bearer user-key"
        and request.headers["x-relay"] == "tenant"
    )
    assert json.loads(request.content)["model"] == "openai/gpt-oss-120b"


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.2/v1",
        "https://10.2.3.4/v1",
        "https://172.18.0.1",
        "https://192.168.1.7",
        "https://169.254.169.254",
        "https://100.64.0.1",
        "https://0.0.0.0",
        "https://224.2.3.4",
        "https://[::1]",
        "https://[fc00::1]",
        "https://[fe80::1]",
        "https://[::ffff:127.0.0.1]",
        "https://localhost/v1",
        "https://test.localhost",
        "https://db",
        "https://service.internal.",
        "https://x.lan",
        "https://test.home.arpa",
        "https://host.local",
        "http://relay.example.com/v1",
        "https://openrouter.ai/api/v1/unapproved",
        "https://OPENROUTER.AI./extra",
        "https://user:pass@relay.example.com/v1",
        RELAY + "?x=1",
        RELAY + "#fragment",
        RELAY + "\\x",
        RELAY + "\t",
        RELAY + "\x7f",
        "file:///tmp/config",
    ],
)
def test_endpoint_rejections(url):
    with pytest.raises(ValueError):
        trusted_model_endpoint(url)


def test_allowlist_lockdown_and_wildcard(monkeypatch):
    assert trusted_model_endpoint(RELAY + "/") == RELAY
    monkeypatch.setattr(settings, "MODEL_ALLOWED_ENDPOINTS", " http://intranet:9000/v1 , ")
    assert trusted_model_endpoint("http://intranet:9000/v1/") == "http://intranet:9000/v1"
    with pytest.raises(ValueError):
        trusted_model_endpoint(RELAY)
    monkeypatch.setattr(settings, "MODEL_ALLOWED_ENDPOINTS", "*")
    assert trusted_model_endpoint(RELAY.replace("https:", "http:"))
    with pytest.raises(ValueError):
        trusted_model_endpoint("http://intranet/v1")
    monkeypatch.setattr(settings, "ALLOW_CUSTOM_MODEL_ENDPOINTS", False)
    with pytest.raises(ValueError):
        trusted_model_endpoint(RELAY)
    assert trusted_model_endpoint(DEFAULT_BASE_URLS[LLMProvider.GROQ])


async def test_dns_mixed_answers_rebinding_and_lookup_failure(monkeypatch):
    lookup = MagicMock(
        side_effect=[
            [dns_record("8.8.8.8")],
            [dns_record("8.8.8.8"), dns_record("10.0.0.5")],
            socket.gaierror(),
            socket.gaierror(),
        ]
    )
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    adapter = LiteLLMAdapter(resolve(llmProvider="custom", llmBaseUrl=RELAY, llmApiKey="key"))
    assert await adapter.validate_config()
    async with model_http_client(RELAY, 1) as client:
        with pytest.raises(ValueError):
            await client.get(RELAY)
        assert await adapter.validate_config()
        with pytest.raises(socket.gaierror):
            await client.get(RELAY)
    validate_outbound_endpoint_ip(DEFAULT_BASE_URLS[LLMProvider.XAI])
    assert lookup.call_count == 4


@pytest.mark.parametrize("name", ["azure", "custom"])
async def test_missing_required_base(name):
    with pytest.raises(LLMError, match="Base URL"):
        await LiteLLMAdapter(resolve(llmProvider=name, llmApiKey="key")).validate_config()


def test_priority_placeholders_and_provider_switch(monkeypatch):
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://operator.example.com/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "operator-model")
    monkeypatch.setattr(settings, "LLM_API_KEY", "operator-generic")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "operator-specific")
    assert resolve(llmApiKey=" user ", openaiApiKey="specific").api_key == "user"
    assert resolve(llmApiKey="your-api-key-here", openaiApiKey=" specific ").api_key == "specific"
    assert (
        resolve(llmApiKey="sk-your-api-key", openaiApiKey="sk-your-invalid").api_key
        == "operator-generic"
    )
    monkeypatch.setattr(settings, "LLM_API_KEY", "***key")
    assert resolve().api_key == "operator-specific"
    assert resolve().model == "operator-model" and resolve().base_url == settings.LLM_BASE_URL
    monkeypatch.setattr(settings, "GROQ_API_KEY", "groq-key")
    cfg = resolve(llmProvider="groq")
    assert cfg.model == DEFAULT_MODELS[LLMProvider.GROQ] and cfg.api_key == "groq-key"
    assert LiteLLMAdapter(cfg)._api_base == DEFAULT_BASE_URLS[LLMProvider.GROQ]


def test_unowned_urls_never_inherit_operator_secrets(monkeypatch):
    monkeypatch.setattr(settings, "LLM_API_KEY", "generic-secret")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "specific-secret")
    for url in [RELAY, DEFAULT_BASE_URLS[LLMProvider.XAI]]:
        assert resolve(llmBaseUrl=url).api_key == ""
        assert resolve(llmBaseUrl=url, openaiApiKey="user-key").api_key == "user-key"
    monkeypatch.setattr(settings, "MODEL_ALLOWED_ENDPOINTS", "*")
    assert resolve(llmBaseUrl=RELAY).api_key == ""
    monkeypatch.setattr(settings, "MODEL_ALLOWED_ENDPOINTS", RELAY)
    assert resolve(llmBaseUrl=RELAY + "/").api_key == "generic-secret"


@pytest.mark.parametrize(
    "headers", ["[1]", "{", {"bad\nname": "ok"}, {"X-Test": "one\r\ntwo"}, {"X": 1}]
)
def test_bad_saved_and_requested_headers(headers):
    with pytest.raises(ValueError):
        resolve(llmCustomHeaders=headers)
    with pytest.raises(ValidationError):
        api.LLMConfigSchema(llmCustomHeaders=headers)
    with pytest.raises(ValidationError):
        api.LLMTestRequest(provider="openai", customHeaders=headers)


async def test_saved_config_to_worker_and_connection(api_env, tmp_path, monkeypatch):  # noqa: F811
    owner, factory = api_env["owner"], api_env["session_factory"]
    async with factory() as db:
        updated = await api.update_my_config(
            api.UserConfigRequest(
                llmConfig=api.LLMConfigSchema(
                    llmProvider="ollama",
                    ollamaBaseUrl=RELAY,
                    llmCustomHeaders={"X-Relay": "header-secret"},
                    llmReasoningEffort="none",
                    groqApiKey="personal-groq-key",
                    subAgentTimeout=17,
                    toolTimeout=7,
                    llmFirstTokenTimeout=3,
                    llmStreamTimeout=2,
                )
            ),
            db,
            owner,
        )
        assert updated.hasEnvApiKey and updated.allowCustomEndpoints
        assert updated.llmConfig["llmReasoningEffort"] == "none"
        from sqlalchemy import select

        row = (
            await db.execute(select(UserConfig).where(UserConfig.user_id == owner.id))
        ).scalar_one()
        assert not any(
            secret in row.llm_config for secret in ("header-secret", "personal-groq-key")
        )

        async def complete(self, request):
            assert self.config.base_url == RELAY and self.config.api_key == "ollama"
            assert request.reasoning_effort == "none" and request.custom_headers == {
                "X-Relay": "header-secret"
            }
            return LLMResponse("ok")

        monkeypatch.setattr(LiteLLMAdapter, "complete", complete)
        result = await api.test_llm_connection(api.LLMTestRequest(provider="ollama"), db, owner)
        assert result.success, result.message

    task = await api_env["client"].post(
        "/api/v1/agent-tasks/", json={"project_id": api_env["project"].id}
    )
    run = AsyncMock()
    monkeypatch.setattr(persistence, "run_standalone_audit", run)
    await persistence.run_v2_task_worker(
        task.json()["id"], factory, workspace_loader=AsyncMock(return_value=tmp_path)
    )
    pipeline, service = run.await_args.args
    assert (pipeline.agent_timeout_seconds, pipeline.tool_timeout_seconds) == (17, 7)
    assert (service.config.llm_first_token_timeout, service.config.llm_stream_timeout) == (3, 2)
    ctx = AuditToolContext(
        "task",
        "review",
        "critic",
        tmp_path,
        MagicMock(),
        MagicMock(),
        MagicMock(),
        tool_timeout_seconds=pipeline.tool_timeout_seconds,
    )
    assert all(t.timeout_seconds == 7 for t in build_tools_for_role("critic", ctx).values())


async def test_env_metadata_hides_credentials_and_honors_lockdown(monkeypatch):
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-your-placeholder")
    monkeypatch.setattr(settings, "MODEL_ALLOWED_ENDPOINTS", RELAY)
    personal = await api.get_my_config(db_with(), USER)
    assert (
        not personal.hasEnvApiKey
        and not personal.allowCustomEndpoints
        and personal.envProvider == "openai"
    )
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "private-key")
    personal = await api.get_my_config(db_with(), USER)
    assert personal.hasEnvApiKey and "private-key" not in personal.model_dump_json()
    assert all(personal.llmConfig[field] == "" for field in SENSITIVE_LLM_FIELDS)
    with pytest.raises(ValidationError):
        api.LLMConfigSchema(llmReasoningEffort="invalid")


@pytest.mark.parametrize("stage", ["connect", "first", "gap"])
async def test_stream_timeouts_close_response(monkeypatch, stage):
    import litellm

    cfg = LLMConfig(LLMProvider.OPENAI, "user-key", "test")
    timed = replace(cfg, llm_first_token_timeout=0.02, llm_stream_timeout=0.02)
    assert LLMFactory._get_cache_key(timed) != LLMFactory._get_cache_key(cfg)
    adapter = LiteLLMAdapter(timed)
    closed = []

    async def stream():
        try:
            if stage == "gap":
                yield {"choices": [{"delta": {"content": "a"}}]}
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    async def complete(**kwargs):
        if stage == "connect":
            await asyncio.Event().wait()
        return stream()

    monkeypatch.setattr(litellm, "acompletion", complete)
    monkeypatch.setattr(adapter, "_request_client", lambda: None)
    events = [
        event async for event in adapter.stream_complete(LLMRequest([LLMMessage("user", "hello")]))
    ]
    assert events[-1]["error_type"] == "timeout"
    if stage != "connect":
        assert closed


@pytest.mark.parametrize(
    "provider,streaming",
    [
        (name, mode)
        for name in (
            "openai_compatible",
            "deepseek",
            "gemini",
            "claude",
            "ollama",
            "baidu",
            "doubao",
            "minimax",
        )
        for mode in ((False,) if LLMProvider(name) in NATIVE_ONLY_PROVIDERS else (False, True))
    ],
)
async def test_custom_endpoint_redirect_stops_on_pinned_address(provider, streaming, monkeypatch):
    cfg = resolve(llmProvider=provider, llmBaseUrl=RELAY, llmApiKey="user:key")
    adapter = LLMFactory._instantiate_adapter(cfg)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [dns_record("8.8.8.8")])
    targets = []

    async def redirect(_, request):
        targets.append((request.url.host, request.url.path))
        return httpx.Response(307, headers={"Location": "/moved"}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", redirect)
    request = LLMRequest([LLMMessage("user", "hello")])
    try:
        if streaming:
            events = [event async for event in adapter.stream_complete(request)]
            assert events[-1]["type"] == "error"
        else:
            from litellm.exceptions import InternalServerError

            with pytest.raises((httpx.HTTPStatusError, LLMError, InternalServerError)):
                await adapter._send_request(request)
    finally:
        await adapter.close()
    assert targets and all(host == "8.8.8.8" and path != "/moved" for host, path in targets)
