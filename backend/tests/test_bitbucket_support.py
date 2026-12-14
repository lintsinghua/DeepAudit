from base64 import b64decode
from contextlib import asynccontextmanager
from pathlib import Path
from subprocess import CompletedProcess
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

# isort: split
from app.api.v1.endpoints import agent_tasks, config
from app.core.encryption import SENSITIVE_OTHER_FIELDS, decrypt_config, encrypt_config
from app.models.audit import AuditTask
from app.services import scanner
from app.services.audit_engine import workspace_loader
from app.utils import git_transport, repo_utils

REPO = "https://bitbucket.org/ws/repo"
API = "https://api.bitbucket.org/2.0/repositories/ws/repo"


@pytest.mark.parametrize(
    "suffix", ["", ".git", "/", "/src/feature/path/to/file.py", ".git/src/main/"]
)
def test_bitbucket_repository_urls(suffix):
    assert repo_utils.parse_repository_url(REPO + suffix, "bitbucket") == {
        "owner": "ws",
        "repo": "repo",
        "project_path": "ws/repo",
        "base_url": "https://api.bitbucket.org/2.0",
        "server_url": "https://bitbucket.org",
    }


async def test_custom_origin_applies_to_api_and_credentialed_git_urls(monkeypatch, public_git_dns):
    origin = "https://code.example:8443"
    monkeypatch.setattr(repo_utils.settings, "BITBUCKET_ORIGIN", origin)
    info = repo_utils.parse_repository_url(f"{origin}/ws/repo.git", "bitbucket")
    assert info["base_url"] == f"{origin}/2.0"
    assert git_transport.validate_git_url(
        "https://user:pass@code.example:8443/ws/repo", "bitbucket"
    )
    for other in (REPO, "http://code.example:8443/ws/repo", "https://code.example/ws/repo"):
        with pytest.raises(ValueError):
            repo_utils.parse_repository_url(other, "bitbucket")
        assert not git_transport.validate_git_url(
            other.replace("://", "://user:pass@"), "bitbucket"
        )
    client = MagicMock()
    monkeypatch.setattr(scanner, "git_http_client", client)
    with pytest.raises(ValueError):
        await scanner.bitbucket_api(f"{API}/refs/branches", "personal-token")
    client.assert_not_called()


def test_bitbucket_token_is_encrypted_and_operator_fallback_is_admin_only(monkeypatch):
    monkeypatch.setattr(repo_utils.settings, "BITBUCKET_TOKEN", "operator-token")
    assert "bitbucketToken" in SENSITIVE_OTHER_FIELDS
    assert config.get_default_config()["otherConfig"]["bitbucketToken"] == ""
    saved = config.OtherConfigSchema(bitbucketToken="personal-token").model_dump(exclude_none=True)
    encrypted = encrypt_config(saved, SENSITIVE_OTHER_FIELDS)
    assert "personal-token" not in encrypted["bitbucketToken"]
    assert decrypt_config(encrypted, SENSITIVE_OTHER_FIELDS) == saved
    for admin in (True, False):
        assert (
            repo_utils.repository_token("bitbucket", saved, is_superuser=admin) == "personal-token"
        )
    assert repo_utils.repository_token("bitbucket", {}, is_superuser=True) == "operator-token"
    assert repo_utils.repository_token("bitbucket", {}, is_superuser=False) is None


async def test_branches_follow_opaque_next_with_basic_auth(monkeypatch):
    first = f"{API}/refs/branches?pagelen=100"
    second = f"{API}/refs/branches?after=opaque%2Fcursor"
    requests = []

    def respond(request):
        requests.append(str(request.url))
        assert request.headers["authorization"] == "Basic dXNlcjphcHBfcGFzc3dvcmQ="
        page = (
            {"values": [{"name": "main"}], "next": second}
            if len(requests) == 1
            else {"values": [{"name": "feature/api"}]}
        )
        return httpx.Response(200, json=page)

    monkeypatch.setattr(
        git_transport, "GitHTTPTransport", lambda **kw: httpx.MockTransport(respond)
    )
    assert await scanner.get_bitbucket_branches(REPO, "user:app_password") == [
        "main",
        "feature/api",
    ]
    assert requests == [first, second]


async def test_paginated_files_filter_and_encode_raw_urls_on_configured_origin(monkeypatch):
    origin = "https://mirror.example:8443"
    monkeypatch.setattr(repo_utils.settings, "BITBUCKET_ORIGIN", origin)
    source = f"{origin}/2.0/repositories/ws/repo/src/release%2Fv1/"
    requests = []

    def respond(request):
        requests.append(str(request.url))
        assert request.headers["authorization"] == "Bearer repo-token"
        if len(requests) == 1:
            return httpx.Response(
                200,
                json={
                    "values": [
                        {"type": "commit_directory", "path": "folder.py"},
                        {"type": "commit_file", "path": "one.go"},
                        {"type": "commit_file", "path": "logo.png"},
                        {"type": "commit_file", "path": "vendor/lib.js"},
                    ],
                    "next": "?cursor=second",
                },
            )
        return httpx.Response(
            200,
            json={
                "values": [
                    {"type": "commit_file", "path": "src/private/key.py"},
                    {
                        "type": "commit_file",
                        "path": "src/two #1?.py",
                        "links": {"self": {"href": "https://elsewhere.example/"}},
                    },
                ]
            },
        )

    monkeypatch.setattr(
        git_transport, "GitHTTPTransport", lambda **kw: httpx.MockTransport(respond)
    )
    files = await scanner.get_bitbucket_files(
        f"{origin}/ws/repo", "release/v1", "repo-token", ["private/"]
    )
    assert requests == [source + "?max_depth=10&pagelen=100", source + "?cursor=second"]
    assert files == [
        {"path": "one.go", "url": source + "one.go"},
        {"path": "src/two #1?.py", "url": source + "src/two%20%231%3F.py"},
    ]


@pytest.mark.parametrize(
    "next_url",
    [
        "https://bitbucket.org/2.0/next",
        "http://api.bitbucket.org/2.0/next",
        "https://api.bitbucket.org:444/2.0/next",
        "//other.example/2.0/next",
        "https://user@api.bitbucket.org/2.0/next",
    ],
)
async def test_untrusted_next_stops_before_sending_credentials(monkeypatch, next_url):
    api = AsyncMock(return_value={"values": [], "next": next_url})
    monkeypatch.setattr(scanner, "bitbucket_api", api)
    with pytest.raises(ValueError, match="Bitbucket API"):
        await scanner.get_bitbucket_branches(REPO, "secret")
    api.assert_awaited_once()


@pytest.mark.parametrize(
    "status,error",
    [(302, RuntimeError), (401, RuntimeError), (403, RuntimeError), (404, FileNotFoundError)],
)
async def test_api_errors_omit_response_body_and_never_follow_redirects(monkeypatch, status, error):
    def respond(request):
        assert request.url.host == "api.bitbucket.org"
        return httpx.Response(
            status, headers={"Location": "https://elsewhere.example/"}, text="personal-token"
        )

    monkeypatch.setattr(
        git_transport, "GitHTTPTransport", lambda **kw: httpx.MockTransport(respond)
    )
    with pytest.raises(error, match=str(status)) as caught:
        await scanner.bitbucket_api(f"{API}/refs/branches", "personal-token")
    assert "personal-token" not in str(caught.value)


@pytest.mark.parametrize("second", ["cycle", "limit", "missing", "invalid"])
async def test_incomplete_bitbucket_listing_never_returns_partial_results(monkeypatch, second):
    first = f"{API}/refs/branches?pagelen=100"
    next_url = f"{API}/refs/branches?page=2"
    last = {
        "cycle": {"values": [], "next": first},
        "limit": {"values": [], "next": next_url + "&more=1"},
        "missing": FileNotFoundError("404"),
        "invalid": {"values": {}},
    }[second]
    api = AsyncMock(side_effect=[{"values": [{"name": "main"}], "next": next_url}, last])
    monkeypatch.setattr(scanner, "MAX_LIST_PAGES", 2 if second == "limit" else 500)
    monkeypatch.setattr(scanner, "bitbucket_api", api)
    with pytest.raises(scanner.ListingTruncatedError):
        await scanner.get_bitbucket_branches(REPO)
    assert api.await_count == 2


@pytest.mark.parametrize(
    "token,header", [("access", "Bearer access"), ("user:pass", "Basic dXNlcjpwYXNz"), (None, None)]
)
async def test_scan_uses_same_auth_for_tree_and_raw_file(
    monkeypatch, public_git_dns, token, header
):
    task = AuditTask(
        id="audit", project_id="p", created_by="owner", status="pending", branch_name="main"
    )
    project = SimpleNamespace(
        source_type="repository",
        repository_type="bitbucket",
        repository_url=REPO,
        default_branch="main",
    )
    db = MagicMock(spec=AsyncSession)
    project.id = task.project_id
    project.owner_id = task.created_by
    creator = SimpleNamespace(id=task.created_by, role="member", is_active=True)
    db.get.side_effect = [task, project, creator]

    @asynccontextmanager
    async def session():
        yield db

    requests = []

    def respond(request):
        requests.append((str(request.url), request.headers.get("authorization")))
        if request.url.path.endswith("/"):
            return httpx.Response(
                200, json={"values": [{"type": "commit_file", "path": "main.py"}]}
            )
        return httpx.Response(200, text="print(42)")

    llm = AsyncMock()
    llm.analyze_code.return_value = {"issues": [], "quality_score": 100}
    monkeypatch.setattr(scanner, "LLMService", lambda **kw: llm)
    monkeypatch.setattr(
        git_transport, "GitHTTPTransport", lambda **kw: httpx.MockTransport(respond)
    )
    await scanner.scan_repo_task(task.id, session, {"otherConfig": {"bitbucketToken": token}})
    assert requests == [
        (f"{API}/src/main/?max_depth=10&pagelen=100", header),
        (f"{API}/src/main/main.py", header),
    ]
    llm.analyze_code.assert_awaited_once_with("print(42)", "python")
    assert (task.status, task.scanned_files) == ("completed", 1)


@pytest.mark.parametrize(
    "token,credentials",
    [
        ("access-token", "x-token-auth:access-token"),
        ("user:app_password", "user:app_password"),
        (None, "url-user:url-secret"),
    ],
)
async def test_bitbucket_workspace_clone_scopes_credentials(
    monkeypatch, public_git_dns, tmp_path, token, credentials
):
    project = SimpleNamespace(
        source_type="repository",
        repository_type="bitbucket",
        default_branch="main",
        repository_url="https://url-user:url-secret@bitbucket.org/ws/repo/src/main/",
    )
    monkeypatch.setattr(workspace_loader, "_WORKSPACE_ROOT", tmp_path)

    def clone(args, *, env, timeout, cancel_check):
        assert not cancel_check()
        assert "http.followRedirects=false" in args
        assert "--config-env=http.https://bitbucket.org/.extraHeader=DEEPAUDIT_GIT_AUTH" in args
        assert args[-3:-1] == ["--", REPO + ".git"]
        auth = env["DEEPAUDIT_GIT_AUTH"]
        assert auth.startswith("Authorization: Basic ")
        encoded = auth.split()[-1]
        assert b64decode(encoded).decode() == credentials
        assert all(secret not in " ".join(args) for secret in ("url-secret", credentials, encoded))
        if token:
            assert token not in " ".join(args)
        (Path(args[-1]) / "main.py").write_text("pass")
        return CompletedProcess(args, 0)

    monkeypatch.setattr(agent_tasks, "run_git_clone", clone)
    root = await agent_tasks._get_project_root(project, "audit", bitbucket_token=token)
    assert (Path(root) / "main.py").read_text() == "pass"


async def test_clone_error_keeps_remote_output_private(monkeypatch, public_git_dns, tmp_path):
    monkeypatch.setattr(workspace_loader, "_WORKSPACE_ROOT", tmp_path)
    project = SimpleNamespace(
        source_type="repository", repository_type="bitbucket", repository_url=REPO
    )

    def fail(args, *, env, **kwargs):
        return CompletedProcess(args, 1, stderr="remote: " + env["DEEPAUDIT_GIT_AUTH"])

    with pytest.raises(RuntimeError, match="Bitbucket") as caught:
        await workspace_loader.load_project_workspace(
            project, "audit", branch_name="main", bitbucket_token="secret", git_clone_fn=fail
        )
    assert "remote:" not in str(caught.value)
