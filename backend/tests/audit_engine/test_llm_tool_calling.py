import json
from dataclasses import asdict
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import httpx
import pytest
from app.services.llm.adapters.litellm_adapter import LiteLLMAdapter
from app.services.llm.factory import LLMFactory
from app.services.llm.prompt_cache import prompt_cache_manager
from app.services.llm.service import LLMService
from app.services.llm.types import (
    DEFAULT_BASE_URLS,
    DEFAULT_MODELS,
    LLMConfig,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    LLMUsage,
    trusted_model_endpoint,
)

CALL = {"id": "c1", "type": "function", "function": {"name": "read", "arguments": '{"line":2}'}}
TOOL = {"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}}
HISTORY = [
    {"role": "system", "content": "Shared rules"},
    {"role": "user", "content": "Review the source"},
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [CALL],
        "reasoning_content": "select file",
    },
    {"role": "tool", "content": "line two", "name": "read", "tool_call_id": "c1"},
]
USAGE = {
    "prompt_tokens": 40,
    "completion_tokens": 10,
    "total_tokens": 50,
    "cached_tokens": 20,
    "reasoning_tokens": 4,
    "cost_usd": 0.012,
}


def config(provider=LLMProvider.OPENROUTER, **kwargs):
    return LLMConfig(provider, "local-test", DEFAULT_MODELS[provider], **kwargs)


@pytest.fixture
def sdk(monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm

    return litellm


def test_dataclasses_round_trip_and_legacy_defaults():
    messages = [LLMMessage.from_dict(m) for m in HISTORY]
    request = LLMRequest(
        messages,
        tools=[TOOL],
        tool_choice="auto",
        parallel_tool_calls=False,
        reasoning_effort="medium",
        extra_body={"tag": 1},
    )
    raw = json.loads(json.dumps(asdict(request)))
    assert raw["messages"][2]["content"] is None
    assert raw["tools"] == [TOOL] and raw["parallel_tool_calls"] is False
    assert [m.to_dict() for m in messages] == HISTORY
    response = LLMResponse("", usage=LLMUsage(**USAGE), tool_calls=[CALL], reasoning_content="read")
    assert asdict(response)["usage"] == USAGE
    assert LLMMessage("assistant").to_dict() == {"role": "assistant", "content": ""}
    assert LLMRequest([LLMMessage("user", "hello")]).tools is None
    assert config().max_tokens == 4096 and LLMUsage(1, 2, 3).cost_usd is None


@pytest.mark.parametrize("provider", list(LLMProvider))
def test_output_token_limit_floors_and_explicit_overrides(provider):
    floor = {LLMProvider.OLLAMA: 4096, LLMProvider.DEEPSEEK: 8192}.get(provider, 16384)
    assert config(provider).output_token_limit() == floor
    cfg = config(provider, reasoning_effort="high")
    assert cfg.output_token_limit(effort="none") == floor
    assert cfg.output_token_limit() == 32768
    assert cfg.output_token_limit(200) == 200
    assert config(provider, max_tokens=6000).output_token_limit(effort="low") == 32768
    assert config(provider, max_tokens=65536).output_token_limit() == 65536


def test_openrouter_settings_and_endpoint(monkeypatch):
    from app.services.llm import service as llm_service_module
    from app.services.llm import types as llm_types_module

    for settings in (llm_service_module.settings, llm_types_module.settings):
        monkeypatch.setattr(settings, "LLM_PROVIDER", "openai")
        monkeypatch.setattr(settings, "LLM_API_KEY", "")
        monkeypatch.setattr(settings, "LLM_MODEL", None)
        monkeypatch.setattr(settings, "LLM_BASE_URL", None)
        monkeypatch.setattr(settings, "LLM_MAX_TOKENS", 4096)
        monkeypatch.setattr(settings, "LLM_REASONING_EFFORT", None)
        monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
        monkeypatch.setattr(settings, "OPENAI_BASE_URL", None)
        monkeypatch.setattr(settings, "EMBEDDING_BASE_URL", None)
        monkeypatch.setattr(settings, "MODEL_ALLOWED_ENDPOINTS", "")
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-key")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "medium")
    user = {"llmProvider": "OpenRouter"}
    cfg = LLMService({"llmConfig": user}).config
    assert (cfg.api_key, cfg.reasoning_effort) == ("environment-key", "medium")
    assert cfg.model == DEFAULT_MODELS[LLMProvider.OPENROUTER]
    base = DEFAULT_BASE_URLS[LLMProvider.OPENROUTER]
    assert trusted_model_endpoint(base + "/") == base
    with pytest.raises(ValueError):
        trusted_model_endpoint(base + "/unapproved")
    adapter = LiteLLMAdapter(cfg)
    assert adapter._api_base == base and adapter._litellm_model == "openai/" + cfg.model
    local = LLMService(
        {"llmConfig": {**user, "openrouterApiKey": "user-key", "llmReasoningEffort": "none"}}
    )
    assert (local.config.api_key, local.config.reasoning_effort) == ("user-key", "none")
    assert local.config.output_token_limit() == 16384 < cfg.output_token_limit()
    assert cfg.output_token_limit(200) == 200


@pytest.mark.parametrize(
    ("provider", "base", "reasoning"),
    [
        (LLMProvider.OPENROUTER, None, {"reasoning": "detail"}),
        (
            LLMProvider.OPENAI,
            DEFAULT_BASE_URLS[LLMProvider.OPENROUTER],
            {"reasoning_content": "detail"},
        ),
        (LLMProvider.DEEPSEEK, None, {"provider_specific_fields": {"reasoning": "detail"}}),
    ],
)
async def test_nonstream_native_protocol(monkeypatch, sdk, provider, base, reasoning):
    cfg = config(provider, base_url=base, reasoning_effort="high")
    adapter = LiteLLMAdapter(cfg)
    monkeypatch.setattr(adapter, "_request_client", lambda: object())
    monkeypatch.setattr(LLMFactory, "create_adapter", lambda _: adapter)
    svc = LLMService()
    svc._config = cfg
    message = NS(
        content=None,
        tool_calls=[NS(id="c1", type="function", function=NS(**CALL["function"]))],
        **reasoning,
    )
    usage = NS(
        prompt_tokens=40,
        completion_tokens=10,
        total_tokens=50,
        cache_read_input_tokens=20,
        completion_tokens_details={"reasoning_tokens": 4},
        cost=0.012,
    )
    complete = AsyncMock(
        return_value=NS(
            choices=[NS(message=message, finish_reason="tool_calls")], model=cfg.model, usage=usage
        )
    )
    monkeypatch.setattr(sdk, "acompletion", complete)
    choice = {"type": "function", "function": {"name": "read"}}
    extra = {"tag": "test", "reasoning": {"exclude": False}}
    response = await svc.chat_completion(
        HISTORY, tools=[TOOL], tool_choice=choice, parallel_tool_calls=False, extra_body=extra
    )
    kwargs = complete.await_args.kwargs
    assert (
        kwargs["tools"] == [TOOL]
        and kwargs["tool_choice"] == choice
        and kwargs["parallel_tool_calls"] is False
    )
    assert kwargs["messages"][-1] == HISTORY[-1] and kwargs["messages"][-2]["tool_calls"] == [CALL]
    if provider == LLMProvider.DEEPSEEK:
        assert kwargs["reasoning_effort"] == "high" and kwargs["extra_body"] == extra
        assert kwargs["messages"][-2]["reasoning_content"] == "select file"
    else:
        assert "reasoning_effort" not in kwargs
        assert kwargs["extra_body"] == {
            "tag": "test",
            "reasoning": {"exclude": False, "effort": "high"},
        }
        assert kwargs["messages"][-2]["reasoning"] == "select file"
    assert extra == {"tag": "test", "reasoning": {"exclude": False}}
    assert kwargs["max_tokens"] > 4096
    assert response == {
        "content": "",
        "finish_reason": "tool_calls",
        "usage": USAGE,
        "tool_calls": [CALL],
        "reasoning_content": "detail",
    }


async def test_interleaved_stream_and_trailing_usage(monkeypatch, sdk):
    adapter = LiteLLMAdapter(config(reasoning_effort="low"))
    monkeypatch.setattr(adapter, "_request_client", lambda: object())
    monkeypatch.setattr(LLMFactory, "create_adapter", lambda _: adapter)
    svc = LLMService()
    svc._config = adapter.config

    def part(index, name, args, id=None):
        return NS(index=index, id=id, type="function", function=NS(name=name, arguments=args))

    async def stream():
        for delta in (
            NS(reasoning="one", tool_calls=[part(1, "se", '{"term":', "b")]),
            NS(
                provider_specific_fields={"reasoning_content": " two"},
                content="hi",
                tool_calls=[part(0, "read", '{"line":', "c1"), part(1, "arch", '"red"}')],
            ),
            NS(tool_calls=[part(0, None, "2}")]),
        ):
            yield NS(choices=[NS(delta=delta, finish_reason=None)])
        yield NS(choices=[NS(delta=NS(), finish_reason="tool_calls")])
        yield NS(
            choices=[],
            usage=NS(
                prompt_tokens=40,
                completion_tokens=10,
                total_tokens=50,
                prompt_tokens_details={"cached_tokens": 20},
                completion_tokens_details=NS(reasoning_tokens=4),
                cost=0.012,
            ),
        )

    complete = AsyncMock(return_value=stream())
    monkeypatch.setattr(sdk, "acompletion", complete)
    events = [
        e
        async for e in svc.chat_completion_stream(
            HISTORY,
            tools=[TOOL],
            tool_choice="required",
            parallel_tool_calls=True,
            reasoning_effort="high",
            extra_body={"tag": "x"},
            max_tokens=200,
        )
    ]
    kwargs = complete.await_args.kwargs
    assert kwargs["stream_options"] == {"include_usage": True} and kwargs["stream"]
    assert kwargs["extra_body"] == {"tag": "x", "reasoning": {"effort": "high"}}
    assert (
        kwargs["parallel_tool_calls"]
        and kwargs["tools"] == [TOOL]
        and kwargs["tool_choice"] == "required"
    )
    assert kwargs["max_tokens"] == 200 and kwargs["messages"][-1] == HISTORY[-1]
    assert [e["accumulated"] for e in events if e["type"] == "reasoning"] == ["one", "one two"]
    assert [e["content"] for e in events if e["type"] == "token"] == ["hi"]
    assert [e["index"] for e in events if e["type"] == "tool_call_delta"] == [1, 0, 1, 0]
    assert [e for e in events if e["type"] == "done"] == [events[-1]]
    assert events[-1] == {
        "type": "done",
        "content": "hi",
        "reasoning_content": "one two",
        "finish_reason": "tool_calls",
        "usage": USAGE,
        "tool_calls": [
            CALL,
            {
                "id": "b",
                "type": "function",
                "function": {"name": "search", "arguments": '{"term":"red"}'},
            },
        ],
    }


def test_cache_breakpoint_stays_on_shared_prefix(monkeypatch):
    monkeypatch.setattr(prompt_cache_manager.config, "min_system_prompt_tokens", 1)
    request = LLMRequest([LLMMessage.from_dict(m) for m in HISTORY])
    claude = LiteLLMAdapter(config(LLMProvider.CLAUDE))
    messages = claude._request_kwargs(request)["messages"]
    assert messages[1]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert messages[2:] == HISTORY[2:]
    request.messages.append(LLMMessage("user", "follow up"))
    assert claude._request_kwargs(request)["messages"][:2] == messages[:2]
    assert (
        LiteLLMAdapter(config(LLMProvider.OPENAI))._request_kwargs(request)["messages"][:2]
        == HISTORY[:2]
    )


async def test_openrouter_wire_model_and_reasoning(sdk):
    """Exercise LiteLLM's prefix stripping and the OpenAI client on a local transport."""
    adapter = LiteLLMAdapter(config())
    requests = []

    def handle(request):
        requests.append((str(request.url), json.loads(request.content)))
        return httpx.Response(
            200,
            json={
                "id": "example",
                "object": "chat.completion",
                "created": 1,
                "model": adapter.config.model,
                "usage": {
                    "prompt_tokens": 40,
                    "completion_tokens": 10,
                    "total_tokens": 50,
                    "cost": 0.012,
                    "prompt_tokens_details": {"cached_tokens": 20},
                    "completion_tokens_details": {"reasoning_tokens": 4},
                },
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "ok", "reasoning": "check"},
                    }
                ],
            },
        )

    adapter._client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    try:
        result = await adapter._send_request(
            LLMRequest([LLMMessage("user", "hello")], reasoning_effort="low")
        )
    finally:
        await adapter.close()
    assert result.content == "ok" and result.reasoning_content == "check"
    assert asdict(result.usage) == USAGE
    url, body = requests[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert body["model"] == DEFAULT_MODELS[LLMProvider.OPENROUTER]
    assert body["reasoning"] == {"effort": "low"}


async def test_openrouter_wire_stream_trailing_usage(monkeypatch, sdk):
    adapter = LiteLLMAdapter(config())
    base = {
        "id": "stream",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": adapter.config.model,
    }
    chunks = [
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "reasoning": "check"},
                    "finish_reason": None,
                }
            ]
        },
        {"choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 40,
                "completion_tokens": 10,
                "total_tokens": 50,
                "prompt_tokens_details": {"cached_tokens": 20},
                "cost": 0.012,
                "completion_tokens_details": {"reasoning_tokens": 4},
            },
        },
    ]

    async def send(_transport, request):
        data = "".join("data: " + json.dumps({**base, **chunk}) + "\n\n" for chunk in chunks)
        return httpx.Response(
            200,
            request=request,
            headers={"content-type": "text/event-stream"},
            content=(data + "data: [DONE]\n\n").encode(),
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    try:
        events = [
            e async for e in adapter.stream_complete(LLMRequest([LLMMessage("user", "hello")]))
        ]
    finally:
        await adapter.close()
    assert events[-1]["type"] == "done", events
    assert events[-1]["reasoning_content"] == "check" and events[-1]["content"] == "ok"
    assert events[-1]["usage"] == USAGE
