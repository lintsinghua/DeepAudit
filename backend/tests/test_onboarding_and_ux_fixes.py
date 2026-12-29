"""Regression tests for onboarding, Compose healthchecks, ZIP extraction, and LLM diagnostics."""

import io
import socket
import stat
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml
from app.api.v1.endpoints import config as config_api
from app.core.config import Settings
from app.services.archive import ArchiveError, extract_zip, validate_zip
from app.services.llm import types as llm_types
from app.services.llm.adapters.litellm_adapter import LiteLLMAdapter
from app.services.llm.types import (
    EndpointPolicyError,
    LLMError,
    LLMProvider,
    trusted_model_endpoint,
)


def _empty_db():
    db = AsyncMock()
    db.execute.return_value = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    return db


def test_empty_bootstrap_admin_env_vars_normalize_to_none():
    cfg = Settings(
        SECRET_KEY="a" * 32,
        BOOTSTRAP_ADMIN_EMAIL="",
        BOOTSTRAP_ADMIN_PASSWORD="   ",
        _env_file=None,
    )
    assert cfg.BOOTSTRAP_ADMIN_EMAIL is None
    assert cfg.BOOTSTRAP_ADMIN_PASSWORD is None

    trimmed = Settings(
        SECRET_KEY="a" * 32,
        BOOTSTRAP_ADMIN_EMAIL="  admin@example.com  ",
        BOOTSTRAP_ADMIN_PASSWORD="strong-bootstrap-password",
        _env_file=None,
    )
    assert trimmed.BOOTSTRAP_ADMIN_EMAIL == "admin@example.com"
    assert trimmed.BOOTSTRAP_ADMIN_PASSWORD.get_secret_value() == "strong-bootstrap-password"


def test_compose_healthchecks_and_env_template_contract():
    root = Path(__file__).resolve().parents[2]
    for compose_name in (
        "docker-compose.yml",
        "docker-compose.prod.yml",
        "docker-compose.prod.cn.yml",
    ):
        services = yaml.safe_load((root / compose_name).read_text())["services"]
        assert "healthcheck" in services["backend"], f"{compose_name} missing backend healthcheck"
        frontend_deps = services["frontend"]["depends_on"]
        assert frontend_deps["backend"]["condition"] == "service_healthy"

    env_lines = (root / "backend/env.example").read_text().splitlines()
    for required_key in (
        "SECRET_KEY=",
        "BOOTSTRAP_ADMIN_EMAIL=",
        "BOOTSTRAP_ADMIN_PASSWORD=",
        "ALLOW_PRIVATE_MODEL_ENDPOINTS=false",
        "ZIP_MAX_FILE_BYTES=",
        "ZIP_MAX_EXTRACTED_BYTES=",
        "ZIP_MAX_ENTRIES=",
        "ZIP_MAX_COMPRESSION_RATIO=",
    ):
        assert any(line.startswith(required_key) for line in env_lines), (
            f"backend/env.example missing uncommented {required_key}"
        )

    for prod_compose in ("docker-compose.prod.yml", "docker-compose.prod.cn.yml"):
        backend_env = yaml.safe_load((root / prod_compose).read_text())["services"]["backend"][
            "environment"
        ]
        assert any(
            isinstance(item, str)
            and item == "ALLOW_PRIVATE_MODEL_ENDPOINTS=${ALLOW_PRIVATE_MODEL_ENDPOINTS:-false}"
            for item in backend_env
        ), f"{prod_compose} missing ALLOW_PRIVATE_MODEL_ENDPOINTS default false passthrough"


@pytest.mark.parametrize(
    ("url", "env_overrides", "expected_reason", "expected_hint"),
    [
        (
            "http://93.184.216.34:11434/v1",
            {
                "ALLOW_CUSTOM_MODEL_ENDPOINTS": True,
                "ALLOW_PRIVATE_MODEL_ENDPOINTS": False,
                "MODEL_ALLOWED_ENDPOINTS": "",
            },
            "http_not_allowed",
            "OLLAMA_BASE_URL",
        ),
        (
            "http://192.168.1.20:11434/v1",
            {
                "ALLOW_CUSTOM_MODEL_ENDPOINTS": True,
                "ALLOW_PRIVATE_MODEL_ENDPOINTS": False,
                "MODEL_ALLOWED_ENDPOINTS": "",
            },
            "private_endpoint",
            "OLLAMA_BASE_URL",
        ),
        (
            "http://localhost:8000/v1",
            {
                "ALLOW_CUSTOM_MODEL_ENDPOINTS": True,
                "ALLOW_PRIVATE_MODEL_ENDPOINTS": False,
                "MODEL_ALLOWED_ENDPOINTS": "",
            },
            "private_endpoint",
            "ALLOW_PRIVATE_MODEL_ENDPOINTS=true",
        ),
        (
            "http://host.docker.internal:11434/v1",
            {
                "ALLOW_CUSTOM_MODEL_ENDPOINTS": True,
                "ALLOW_PRIVATE_MODEL_ENDPOINTS": False,
                "MODEL_ALLOWED_ENDPOINTS": "",
            },
            "private_endpoint",
            "OLLAMA_BASE_URL",
        ),
        (
            "https://api.moonshot.cn",
            {
                "ALLOW_CUSTOM_MODEL_ENDPOINTS": True,
                "ALLOW_PRIVATE_MODEL_ENDPOINTS": False,
                "MODEL_ALLOWED_ENDPOINTS": "",
            },
            "official_host_path_mismatch",
            "https://api.moonshot.cn/v1",
        ),
        (
            "https://api.kimi.com/coding/v1",
            {
                "ALLOW_CUSTOM_MODEL_ENDPOINTS": True,
                "ALLOW_PRIVATE_MODEL_ENDPOINTS": False,
                "MODEL_ALLOWED_ENDPOINTS": "http://192.168.1.20:11434/v1",
            },
            "allowlist_restricted",
            "OLLAMA_BASE_URL",
        ),
        (
            "https://relay.example.com/v1",
            {
                "ALLOW_CUSTOM_MODEL_ENDPOINTS": False,
                "ALLOW_PRIVATE_MODEL_ENDPOINTS": False,
                "MODEL_ALLOWED_ENDPOINTS": "",
            },
            "custom_endpoints_disabled",
            "ALLOW_CUSTOM_MODEL_ENDPOINTS=false",
        ),
    ],
)
async def test_test_llm_returns_structured_endpoint_blocked_instead_of_422(
    monkeypatch, url, env_overrides, expected_reason, expected_hint
):
    for key, val in env_overrides.items():
        monkeypatch.setattr(llm_types.settings, key, val)

    with pytest.raises(EndpointPolicyError) as exc:
        trusted_model_endpoint(url)
    assert exc.value.reason == expected_reason
    assert expected_hint in str(exc.value)

    response = await config_api.test_llm_connection(
        config_api.LLMTestRequest(provider="ollama", apiKey="sk-secret-key-12345", baseUrl=url),
        _empty_db(),
        SimpleNamespace(id="owner"),
    )
    assert not response.success
    assert response.debug["error_category"] == "endpoint_blocked"
    assert response.debug["policy_reason"] == expected_reason
    assert expected_hint in response.message
    assert "sk-secret-key-12345" not in response.message


async def test_allow_private_model_endpoints_opt_in_and_invariants(monkeypatch, caplog):
    from app import main as app_main
    from app.services.llm.base_adapter import _reject_redirect, model_http_client
    from app.services.llm.service import LLMService
    from app.services.llm.types import LLMConfig, validate_outbound_endpoint_ip

    # Secure-by-default: disabled unless explicitly opted in.
    default_cfg = Settings(SECRET_KEY="a" * 32, _env_file=None)
    assert default_cfg.ALLOW_PRIVATE_MODEL_ENDPOINTS is False

    monkeypatch.setattr(llm_types.settings, "ALLOW_CUSTOM_MODEL_ENDPOINTS", True)
    monkeypatch.setattr(llm_types.settings, "MODEL_ALLOWED_ENDPOINTS", "")
    monkeypatch.setattr(llm_types.settings, "ALLOW_PRIVATE_MODEL_ENDPOINTS", True)
    monkeypatch.setattr(llm_types.settings, "LLM_API_KEY", "operator-secret")
    monkeypatch.setattr(llm_types.settings, "OPENAI_API_KEY", "operator-openai-secret")

    # Allows local, LAN, Docker host, and custom HTTP endpoints without listing each in .env.
    for url in (
        "http://localhost:8000/v1",
        "http://127.0.0.1:1234/v1/",
        "http://host.docker.internal:11434/v1",
        "http://192.168.1.50:8000/v1",
        "http://10.0.0.8:3000/v1",
        "http://93.184.216.34:11434/v1",
        "https://relay.example.com/v1",
    ):
        assert trusted_model_endpoint(url) == url.rstrip("/")

    # Malformed URLs and official host path typos are still rejected.
    for invalid_url in (
        "file:///etc/passwd",
        "http://user:pass@127.0.0.1:8000/v1",
        "http://127.0.0.1:8000/v1?x=1",
        "http://127.0.0.1:8000/v1#frag",
        "http://127.0.0.1:8000/v1 ",
        "https://api.moonshot.cn",
    ):
        with pytest.raises(EndpointPolicyError):
            trusted_model_endpoint(invalid_url)

    # DNS/IP pinning is skipped when opted in, while redirect protection remains enforced.
    dns_lookup = MagicMock(side_effect=AssertionError("should not block private DNS when opted in"))
    monkeypatch.setattr(socket, "getaddrinfo", dns_lookup)
    validate_outbound_endpoint_ip("http://192.168.1.50:8000/v1")
    adapter = LiteLLMAdapter(
        LLMConfig(
            provider=LLMProvider.OPENAI_COMPATIBLE,
            api_key="user-local-key",
            model="local-qwen",
            base_url="http://192.168.1.50:8000/v1",
        )
    )
    assert await adapter.validate_config() is True
    async with model_http_client("http://192.168.1.50:8000/v1", 5) as client:
        assert client.follow_redirects is False
        assert _reject_redirect in client.event_hooks["response"]
        assert not client.event_hooks["request"]

    # Unowned private URLs still NEVER inherit operator API keys.
    resolved = LLMService(
        {"llmConfig": {"llmProvider": "openai", "llmBaseUrl": "http://192.168.1.50:8000/v1"}}
    ).config
    assert resolved.api_key == ""

    # Explicit lockdown via ALLOW_CUSTOM_MODEL_ENDPOINTS=false or strict allowlist still wins.
    monkeypatch.setattr(llm_types.settings, "MODEL_ALLOWED_ENDPOINTS", "http://10.0.0.1:8000/v1")
    with pytest.raises(EndpointPolicyError) as strict_exc:
        trusted_model_endpoint("http://192.168.1.50:8000/v1")
    assert strict_exc.value.reason == "allowlist_restricted"

    monkeypatch.setattr(llm_types.settings, "MODEL_ALLOWED_ENDPOINTS", "")
    monkeypatch.setattr(llm_types.settings, "ALLOW_CUSTOM_MODEL_ENDPOINTS", False)
    with pytest.raises(EndpointPolicyError) as disabled_exc:
        trusted_model_endpoint("http://192.168.1.50:8000/v1")
    assert disabled_exc.value.reason == "custom_endpoints_disabled"

    # Startup logs emit an explicit security warning when opted in.
    monkeypatch.setattr(llm_types.settings, "ALLOW_CUSTOM_MODEL_ENDPOINTS", True)
    monkeypatch.setattr(app_main, "check_agent_services", AsyncMock(return_value=[]))
    with caplog.at_level("WARNING", logger=app_main.logger.name):
        await app_main._log_startup_services()
    assert "ALLOW_PRIVATE_MODEL_ENDPOINTS=true" in caplog.text


async def test_allow_private_model_endpoints_live_loopback_roundtrip(monkeypatch):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class _MockOpenAIHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            payload = json.dumps(
                {
                    "id": "chatcmpl-local-1",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": "local-vllm-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Hello"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    local_base_url = f"http://127.0.0.1:{port}/v1"

    try:
        monkeypatch.setattr(llm_types.settings, "ALLOW_CUSTOM_MODEL_ENDPOINTS", True)
        monkeypatch.setattr(llm_types.settings, "MODEL_ALLOWED_ENDPOINTS", "")
        monkeypatch.setattr(llm_types.settings, "OLLAMA_BASE_URL", "http://localhost:11434/v1")

        # Default False blocks arbitrary local loopback port.
        monkeypatch.setattr(llm_types.settings, "ALLOW_PRIVATE_MODEL_ENDPOINTS", False)
        blocked = await config_api.test_llm_connection(
            config_api.LLMTestRequest(
                provider="openai_compatible",
                apiKey="local-token",
                model="local-vllm-model",
                baseUrl=local_base_url,
            ),
            _empty_db(),
            SimpleNamespace(id="owner"),
        )
        assert not blocked.success
        assert blocked.debug["error_category"] == "endpoint_blocked"
        assert blocked.debug["policy_reason"] == "private_endpoint"
        assert "ALLOW_PRIVATE_MODEL_ENDPOINTS=true" in blocked.message

        # Opting in allows live HTTP round-trip to arbitrary local port without listing it in .env.
        monkeypatch.setattr(llm_types.settings, "ALLOW_PRIVATE_MODEL_ENDPOINTS", True)
        ok = await config_api.test_llm_connection(
            config_api.LLMTestRequest(
                provider="openai_compatible",
                apiKey="local-token",
                model="local-vllm-model",
                baseUrl=local_base_url,
            ),
            _empty_db(),
            SimpleNamespace(id="owner"),
        )
        assert ok.success, f"Expected live loopback test-llm success, got: {ok}"
        assert ok.response == "Hello"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


async def test_test_llm_distinguishes_dns_auth_and_missing_model(monkeypatch):
    monkeypatch.setattr(llm_types.settings, "ALLOW_CUSTOM_MODEL_ENDPOINTS", True)
    monkeypatch.setattr(llm_types.settings, "MODEL_ALLOWED_ENDPOINTS", "")

    cases = [
        (socket.gaierror(-2, "Name or service not known"), "dns_error"),
        (LLMError("Unauthorized", LLMProvider.MOONSHOT, status_code=401), "auth_invalid_key"),
        (LLMError("Model not found", LLMProvider.MOONSHOT, status_code=404), "model_not_found"),
    ]
    for error, expected_category in cases:
        monkeypatch.setattr(LiteLLMAdapter, "complete", AsyncMock(side_effect=error))
        result = await config_api.test_llm_connection(
            config_api.LLMTestRequest(
                provider="moonshot", apiKey="test-key", model="missing-model"
            ),
            _empty_db(),
            SimpleNamespace(id="owner"),
        )
        assert not result.success
        assert result.debug["error_category"] == expected_category


def test_archive_skips_ignored_dirs_and_oversized_binaries(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_FILE_BYTES", 1024)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("src/App.java", "class App {}\n")
        zf.writestr(".git/objects/pack/pack-huge.pack", b"\x00" * 4096)
        zf.writestr("node_modules/pkg/index.js", "module.exports = 1;\n")
        zf.writestr("__MACOSX/._App.java", "apple-double")
        zf.writestr("target/app-fat.jar", b"PK" + b"\x01" * 4096)
        zf.writestr("assets/banner.png", b"\x89PNG" + b"\x02" * 4096)

    buf.seek(0)
    dest = tmp_path / "extracted"
    with zipfile.ZipFile(buf, "r") as zf:
        extract_zip(zf, str(dest))

    assert (dest / "src/App.java").read_text() == "class App {}\n"
    assert not (dest / ".git").exists()
    assert not (dest / "node_modules").exists()
    assert not (dest / "__MACOSX").exists()
    assert not (dest / "target/app-fat.jar").exists()
    assert not (dest / "assets/banner.png").exists()


def test_archive_reports_exact_file_and_env_var_on_oversized_source_file(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_FILE_BYTES", 1024)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("src/generated.sql", "SELECT 1;\n" * 300)

    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf, pytest.raises(ArchiveError) as exc:
        extract_zip(zf, str(tmp_path / "out"))

    msg = str(exc.value)
    assert "src/generated.sql" in msg
    assert "ZIP_MAX_FILE_BYTES" in msg


def test_archive_compression_ratio_avoids_small_file_false_positives_but_blocks_bombs(monkeypatch):
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_COMPRESSION_RATIO", 50)
    monkeypatch.setattr("app.services.archive.settings.ZIP_MAX_FILE_BYTES", 10 * 1024 * 1024)

    # Small repetitive file (< 1MB) should pass even with >50x ratio
    small_buf = io.BytesIO()
    with zipfile.ZipFile(small_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("config/padding.txt", "A" * (64 * 1024))
    small_buf.seek(0)
    with zipfile.ZipFile(small_buf, "r") as zf:
        assert len(validate_zip(zf)) == 1

    # Large bomb (> 1MB) with high compression ratio must be rejected
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("bomb.txt", "0" * (2 * 1024 * 1024))
    bomb_buf.seek(0)
    with zipfile.ZipFile(bomb_buf, "r") as zf, pytest.raises(ArchiveError) as exc:
        validate_zip(zf)
    assert "bomb.txt" in str(exc.value)
    assert "ZIP_MAX_COMPRESSION_RATIO" in str(exc.value)


def test_archive_still_enforces_security_checks_inside_ignored_dirs(tmp_path):
    # Path traversal inside node_modules must still be rejected
    traversal_buf = io.BytesIO()
    with zipfile.ZipFile(traversal_buf, "w") as zf:
        zf.writestr("node_modules/../../escape.txt", "bad")
    traversal_buf.seek(0)
    with (
        zipfile.ZipFile(traversal_buf, "r") as zf,
        pytest.raises(ArchiveError, match="unsafe path"),
    ):
        validate_zip(zf)

    # Symlinks inside ignored directories (e.g. .git or .venv) are safely skipped and never written
    symlink_buf = io.BytesIO()
    with zipfile.ZipFile(symlink_buf, "w") as zf:
        zf.writestr("src/app.py", "print('ok')\n")
        info = zipfile.ZipInfo(".git/evil-link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    symlink_buf.seek(0)
    dest = tmp_path / "extracted"
    with zipfile.ZipFile(symlink_buf, "r") as zf:
        selected = validate_zip(zf)
        assert [entry.filename for entry in selected] == ["src/app.py"]
        extract_zip(zf, str(dest))
    assert (dest / "src/app.py").read_text() == "print('ok')\n"
    assert not (dest / ".git").exists()
    assert not (dest / ".git/evil-link").is_symlink()
