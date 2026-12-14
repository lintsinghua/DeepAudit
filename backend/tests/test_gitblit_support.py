import base64
import json
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

# isort: split
from app.api import deps
from app.api.v1.endpoints import agent_tasks, config, projects
from app.core.encryption import SENSITIVE_OTHER_FIELDS, decrypt_config, encrypt_config
from app.db.session import get_db
from app.models.audit import AuditTask
from app.services import scanner
from app.services.audit_engine import workspace_loader
from app.utils import git_transport, repo_utils

ORIGIN = "https://gitblit.example:8443"
SUMMARY = f"{ORIGIN}/summary/team!app.git"
CLONE = f"{ORIGIN}/r/team/app.git"


@pytest.fixture(autouse=True)
def gitblit_settings(monkeypatch):
    monkeypatch.setattr(repo_utils.settings, "GITBLIT_ORIGIN", ORIGIN)


@pytest.mark.parametrize(
    "path,owner,name",
    [
        ("r/myrepo.git", "", "myrepo"),
        ("r/team/sub/myrepo.git", "team/sub", "myrepo"),
        ("summary/repo.git", "", "repo"),
        ("summary/team!myrepo.git", "team", "myrepo"),
        ("summary/team%2Fsub%2fmyrepo.git", "team/sub", "myrepo"),
        ("r/team/myrepo/", "team", "myrepo"),
    ],
)
def test_gitblit_repository_urls(path, owner, name):
    project_path = f"{owner}/{name}" if owner else name
    assert repo_utils.parse_repository_url(f"{ORIGIN}/{path}", "gitblit") == {
        "server_url": ORIGIN,
        "base_url": f"{ORIGIN}/r",
        "owner": owner,
        "repo": name,
        "project_path": project_path,
        "clone_url": f"{ORIGIN}/r/{project_path}.git",
    }


@pytest.mark.parametrize(
    "path",
    [
        "r/../repo",
        "r/team/./repo",
        "summary/team!..!secrets.git",
        "summary/%2e%2e%2frepo.git",
        "summary/%252e%252e%252frepo.git",
        "r/team%5c..%5crepo",
        "r//repo",
        "r/.git",
        "summary/",
        "other/repo",
    ],
)
def test_invalid_paths_are_rejected(path):
    with pytest.raises(ValueError):
        repo_utils.parse_repository_url(f"{ORIGIN}/{path}", "gitblit")


async def test_origin_and_address_checked_before_git(monkeypatch):
    run = Mock(side_effect=AssertionError("unexpected Git subprocess"))
    monkeypatch.setattr(subprocess, "run", run)
    for origin in (
        "http://gitblit.example:8443",
        "https://gitblit.example",
        "https://other.example:8443",
    ):
        with pytest.raises(ValueError, match="来源不匹配"):
            await scanner.get_gitblit_branches(f"{origin}/r/app", "secret")
    internal = "http://127.0.0.1:8080"
    monkeypatch.setattr(repo_utils.settings, "GITBLIT_ORIGIN", internal)
    monkeypatch.setattr(git_transport.settings, "GIT_ALLOWED_HOSTS", "")
    with pytest.raises(ValueError, match="未获授权"):
        await scanner.get_gitblit_branches(f"{internal}/r/app", "secret")
    monkeypatch.setattr(git_transport.settings, "GIT_ALLOWED_HOSTS", "127.0.0.1")
    assert git_transport.validate_git_url(f"{internal}/r/app", "gitblit")
    monkeypatch.setattr(repo_utils.settings, "GITBLIT_ORIGIN", "")
    assert not git_transport.validate_git_url(f"{internal}/r/app", "gitblit")
    run.assert_not_called()


def test_personal_credential_and_admin_only_server_fallback(monkeypatch):
    monkeypatch.setattr(repo_utils.settings, "GITBLIT_TOKEN", "operator-secret")
    assert "gitblitToken" in SENSITIVE_OTHER_FIELDS
    personal = config.OtherConfigSchema(gitblitToken="reader:secret").model_dump(exclude_unset=True)
    encrypted = encrypt_config(personal, SENSITIVE_OTHER_FIELDS)
    assert encrypted["gitblitToken"] != personal["gitblitToken"]
    assert decrypt_config(encrypted, SENSITIVE_OTHER_FIELDS) == personal
    assert config.get_default_config()["otherConfig"]["gitblitToken"] == ""
    assert repo_utils.repository_token("gitblit", personal, is_superuser=True) == "reader:secret"
    assert repo_utils.repository_token("gitblit", {}, is_superuser=True) == "operator-secret"
    assert repo_utils.repository_token("gitblit", {}, is_superuser=False) is None


def test_operator_git_configuration_survives_anonymous_and_authenticated_requests(
    monkeypatch, public_git_dns
):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "http.sslCAInfo")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "/certs/intranet-ca.pem")
    _, anonymous = git_transport.gitblit_http_remote(SUMMARY, None)
    assert (
        anonymous["GIT_CONFIG_COUNT"] == "1" and anonymous["GIT_CONFIG_KEY_0"] == "http.sslCAInfo"
    )
    _, authenticated = git_transport.gitblit_http_remote(SUMMARY, "reader:secret")
    assert authenticated["GIT_CONFIG_COUNT"] == "2"
    assert authenticated["GIT_CONFIG_VALUE_0"] == "/certs/intranet-ca.pem"
    assert authenticated["GIT_CONFIG_KEY_1"] == f"http.{ORIGIN}/.extraHeader"


def assert_git_credentials(args, env, credential):
    encoded = base64.b64encode(credential.encode()).decode()
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == f"http.{ORIGIN}/.extraHeader"
    assert env["GIT_CONFIG_VALUE_0"] == f"Authorization: Basic {encoded}"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    for secret in (credential, credential.split(":", 1)[1], encoded, "Authorization:"):
        assert secret not in " ".join(args)


@pytest.mark.parametrize(
    "url,token,credential",
    [
        (SUMMARY, "personal-token", "$gitblit:personal-token"),
        (SUMMARY, "reader:password:with:colons", "reader:password:with:colons"),
        (SUMMARY.replace("https://", "https://reader:legacy-pass@"), None, "reader:legacy-pass"),
    ],
)
async def test_list_heads_uses_pinned_git_and_scoped_environment(
    monkeypatch, public_git_dns, url, token, credential
):
    stdout = "abc\trefs/heads/main\n123\trefs/heads/feature/a\nabc\trefs/tags/v1\n"
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout, ""))
    monkeypatch.setattr(subprocess, "run", run)
    assert await scanner.get_gitblit_branches(url, token) == ["main", "feature/a"]
    args = run.call_args.args[0]
    assert args[-4:] == ["ls-remote", "--heads", "--", CLONE]
    assert "http.curloptResolve=gitblit.example:8443:93.184.216.34" in args
    assert "http.followRedirects=false" in args and "http.proxy=" in args
    assert run.call_args.kwargs["timeout"] > 0
    assert_git_credentials(args, run.call_args.kwargs["env"], credential)


async def test_ssh_heads_use_project_key_and_custom_port(
    monkeypatch, tmp_path, public_git_dns, mock_settings
):
    monkeypatch.setattr(mock_settings, "SSH_CONFIG_PATH", str(tmp_path / "ssh"))
    url = "ssh://reader@gitblit.example:29418/team/app.git"
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "abc\trefs/heads/main\n", ""))
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="SSH"):
        await scanner.get_gitblit_branches(url, "unused-basic-token")
    run.assert_not_called()
    assert await scanner.get_gitblit_branches(url, ssh_private_key="test-only-key") == ["main"]
    args, env = run.call_args.args[0], run.call_args.kwargs["env"]
    assert args[-1] == url and "test-only-key" not in " ".join(args)
    assert "IdentitiesOnly=yes" in env["GIT_SSH_COMMAND"]
    assert "HostKeyAlias=[gitblit.example]:29418" in env["GIT_SSH_COMMAND"]


async def test_shallow_checkout_reads_only_selected_text_within_byte_limit(
    monkeypatch, public_git_dns, tmp_path
):
    monkeypatch.setattr(scanner.settings, "MAX_FILE_SIZE_BYTES", 8)
    process = MagicMock()
    process.__enter__.return_value = process
    process.returncode = 0
    process.communicate.return_value = ("", "")
    outside = tmp_path / "local.py"
    outside.write_text("secret")

    def checkout(args, **kwargs):
        assert_git_credentials(args, kwargs["env"], "$gitblit:test-token")
        root = Path(args[-1])
        files = {
            "src/app.py": "测试",
            "skip.py": "pass",
            "big.py": "测试测试",
            ".git/code.py": "pass",
            "node_modules/lib.js": "test",
            "image.png": "image",
        }
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(content, encoding="utf-8")
        with (root / "src/app.py").open("ab") as source:
            source.write(b"\r\n")
        (root / "link.py").symlink_to(outside)
        return process

    popen = Mock(side_effect=checkout)
    monkeypatch.setattr(subprocess, "Popen", popen)
    for invalid in ("--upload-pack", "../main", "main\n", "/main"):
        with pytest.raises(ValueError, match="分支名"):
            await scanner.get_gitblit_files(SUMMARY, invalid, "test-token")
    popen.assert_not_called()
    files = await scanner.get_gitblit_files(SUMMARY, "feature/one", "test-token", ["skip.py"])
    assert files == [{"path": "src/app.py", "content": "测试\n", "size": 8}]
    args = popen.call_args.args[0]
    assert args[-8:-1] == ["clone", "--depth", "1", "--branch", "feature/one", "--", CLONE]
    assert not Path(args[-1]).exists()


async def test_agent_workspace_uses_the_same_canonical_remote_and_secret_handling(
    monkeypatch, public_git_dns, tmp_path
):
    monkeypatch.setattr(workspace_loader, "_WORKSPACE_ROOT", tmp_path)
    project = SimpleNamespace(
        source_type="repository",
        repository_url=SUMMARY,
        repository_type="gitblit",
        default_branch="main",
    )

    def clone(args, *, env, timeout, cancel_check):
        assert_git_credentials(args, env, "agent:secret")
        assert args[-8:-1] == ["clone", "--depth", "1", "--branch", "release", "--", CLONE]
        (Path(args[-1]) / "app.py").write_text("pass")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(agent_tasks, "run_git_clone", clone)
    root, fingerprint = await agent_tasks._get_project_root(
        project, "task", branch_name="release", gitblit_token="agent:secret", with_fingerprint=True
    )
    assert Path(root, "app.py").read_text() == "pass"
    assert fingerprint == workspace_loader.workspace_fingerprint(Path(root))

    failure = subprocess.CompletedProcess([], 1, stderr="remote diagnostic containing agent:secret")
    with pytest.raises(RuntimeError, match="Gitblit") as error:
        await workspace_loader.load_project_workspace(
            project,
            "task",
            branch_name="release",
            gitblit_token="agent:secret",
            git_clone_fn=Mock(return_value=failure),
        )
    assert "secret" not in str(error.value)


async def test_project_branches_and_files_routes(monkeypatch, public_git_dns):
    db = MagicMock(spec=AsyncSession)
    project = SimpleNamespace(
        id="p",
        owner_id="owner",
        name="Test",
        source_type="repository",
        repository_type="gitblit",
        repository_url=SUMMARY,
        default_branch="main",
    )
    db.get.return_value = project
    encrypted = encrypt_config({"gitblitToken": "personal"}, SENSITIVE_OTHER_FIELDS)
    db.execute.return_value = Mock(
        scalar_one_or_none=lambda: SimpleNamespace(other_config=json.dumps(encrypted))
    )
    app = FastAPI()
    app.include_router(projects.router, prefix="/projects")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(
        id="owner", is_superuser=False
    )
    branches = AsyncMock(return_value=["release", "main"])
    files = AsyncMock(return_value=[{"path": "app.py", "content": "测试", "size": 6}])
    monkeypatch.setattr(projects, "get_gitblit_branches", branches)
    monkeypatch.setattr(projects, "get_gitblit_files", files)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/projects/p/branches")
        assert response.json() == {"branches": ["main", "release"], "default_branch": "main"}
        branches.assert_awaited_once_with(SUMMARY, "personal")
        response = await client.get(
            "/projects/p/files", params={"branch": "release", "exclude_patterns": '["docs/"]'}
        )
        assert response.json() == [{"path": "app.py", "size": 6}]
        files.assert_awaited_once_with(SUMMARY, "release", "personal", ["docs/"])
        project.owner_id = "another-user"
        for route in ("branches", "files"):
            assert (await client.get(f"/projects/p/{route}")).status_code == 403
        assert branches.await_count == files.await_count == 1


async def test_quick_scan_analyzes_the_selected_checkout_without_downloading_again(
    monkeypatch, public_git_dns
):
    task = AuditTask(
        id="scan", project_id="p", created_by="owner", status="pending", branch_name="release"
    )
    project = SimpleNamespace(
        source_type="repository",
        repository_type="gitblit",
        repository_url=SUMMARY,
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

    listing = AsyncMock(return_value=[{"path": "app.py", "content": "print(42)"}])
    monkeypatch.setattr(scanner, "get_gitblit_files", listing)
    fetch = AsyncMock(side_effect=AssertionError("unexpected second download"))
    monkeypatch.setattr(scanner, "fetch_file_content", fetch)
    llm = AsyncMock()
    llm.analyze_code.return_value = {"issues": [], "quality_score": 90}
    monkeypatch.setattr(scanner, "LLMService", lambda **kwargs: llm)
    await scanner.scan_repo_task(
        "scan", session, {"otherConfig": {"gitblitToken": "personal", "llmGapMs": 0}}
    )
    listing.assert_awaited_once()
    assert listing.await_args.args == (SUMMARY, "release", "personal", [])
    assert task.status == "completed" and task.scanned_files == 1
    assert llm.analyze_code.await_args.args[:2] == ("print(42)", "python")
    fetch.assert_not_awaited()
