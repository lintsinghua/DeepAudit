import io
import json
import shlex
import socket
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
import yaml
from fastapi import BackgroundTasks, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# isort: split
from app.api.v1.endpoints import database, projects, scan, ssh_keys
from app.db.base import Base
from app.models.agent_task import AgentTask
from app.models.audit import AuditTask
from app.models.project import Project
from app.models.user import User
from app.models.user_config import UserConfig
from app.services import git_ssh_service, scanner, zip_storage
from app.services.audit_engine import persistence, workspace_loader
from app.utils import git_transport, repo_utils


@pytest.fixture
async def sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(zip_storage.settings, "ZIP_STORAGE_PATH", str(tmp_path / "attachments"))
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        for name in ("owner", "other", "admin"):
            db.add(
                User(
                    id=name,
                    email=f"{name}@example.org",
                    hashed_password="unused",
                    is_superuser=name == "admin",
                    role="admin" if name == "admin" else "member",
                )
            )
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


def test_compose_exposure_and_password_override():
    root = Path(__file__).resolve().parents[2]
    dev = yaml.safe_load((root / "docker-compose.yml").read_text())["services"]
    assert dev["db"]["ports"] == ["127.0.0.1:5432:5432"]
    password = "${POSTGRES_PASSWORD:-postgres}"
    assert f"POSTGRES_PASSWORD={password}" in dev["db"]["environment"]
    assert (
        f"DATABASE_URL=postgresql+asyncpg://postgres:{password}@db:5432/deepaudit"
        in dev["backend"]["environment"]
    )
    for name in ("docker-compose.prod.yml", "docker-compose.prod.cn.yml"):
        backend = yaml.safe_load((root / name).read_text())["services"]["backend"]
        assert backend["ports"] == ["127.0.0.1:8000:8000"]
        assert "no-new-privileges:true" in backend["security_opt"]
        assert {"GIT_ALLOWED_HOSTS", "SSH_ALLOWED_HOSTS"} <= set(backend["environment"])


@pytest.mark.parametrize(
    "url",
    [
        "",
        "/tmp/repo",
        "../repo",
        "~/repo",
        "repo",
        r"C:\repos\code",
        "//git.example/repo",
        "file:///tmp/repo",
        "--depth=2",
        "ext::helper",
        "https:repo",
        "ftp://git.example/repo",
        "git@example.org",
        "user@git.example:repo",
        "git@-host:repo",
        "git@git.example::repo",
        "git@git.example:-option",
        "git@git.example:",
        "ssh://git@host.example:0/repo",
        "ssh://git@host.example:65536/repo",
        "ssh://git@host.example:bad/repo",
        "https://git.example:/repo",
        "http://[::1]other.example/repo",
        " https://git.example/repo",
        "https://git.example/repo\n",
        "git@git.example:r\tepo",
        "https://git.example/one;two",
        "https://git.example/r%0Aepo",
        "ssh://git@git.example/%24cmd",
        "https://public.example@127.0.0.1/repo",
        "https://user:pass@git.example/repo",
        "https://user@public.example@git.example/repo",
        "https://git.example\\@public.example/repo",
        "ssh://git:pass@git.example/repo",
        "git://user@git.example/repo",
        "http://127.0.0.1/repo",
        "git://10.0.0.3/repo",
        "https://172.16.1.5/repo",
        "https://192.168.0.1/repo",
        "git@169.254.169.254:repo",
        "https://100.64.1.2/repo",
        "git://0.0.0.0/repo",
        "http://224.0.0.1/repo",
        "http://192.0.2.3/repo",
        "ssh://git@[::1]/repo",
        "https://[fc00::2]/repo",
        "https://[::ffff:127.0.0.1]/repo",
        "https://db/repo",
        "https://test.localhost/repo",
        "https://git.LOCAL./repo",
        "git@metadata.google.internal:repo",
        "https://127.1/repo",
        "http://0x7f000001/repo",
    ],
)
def test_unsafe_git_urls(url, public_git_dns):
    assert not workspace_loader.validate_git_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://git.example/team/repo.git",
        "http://git.example:8080/group/repo",
        "git://8.8.8.8/repo",
        "git@git.example:team/repo.git",
        "ssh://deployer@git.example:2222/team/repo",
        "https://git.example/",
        "ssh://git@git.example:2222",
        "ssh://git@[2606:4700:4700::1111]/repo",
        "https://git.example/group%20name/repo",
    ],
)
def test_remote_git_urls(url, public_git_dns):
    assert workspace_loader.validate_git_url(url)


def test_embedded_provider_credentials_require_a_trusted_origin(public_git_dns, monkeypatch):
    monkeypatch.setattr(repo_utils.settings, "GITLAB_ORIGIN", "https://git.example")
    assert workspace_loader.validate_git_url("https://oauth2:token@git.example/team/repo", "gitlab")
    for authority in ("oauth2:token@other.example", "a@b@git.example", "a%20b@git.example"):
        assert not workspace_loader.validate_git_url(f"https://{authority}/team/repo", "gitlab")


def test_dns_checks_every_answer_and_fails_closed(monkeypatch):
    def records(*ips):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in ips]

    lookup = Mock(side_effect=[records("8.8.8.8", "10.1.2.3"), [], socket.gaierror()])
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    for _ in range(3):
        assert not workspace_loader.validate_git_url("https://git.example/team/repo")


@pytest.mark.parametrize("setting", ["GIT_ALLOWED_HOSTS", "SSH_ALLOWED_HOSTS"])
def test_internal_exceptions_are_scoped_to_the_transport(setting, public_git_dns, monkeypatch):
    monkeypatch.setattr(git_transport.settings, setting, " db, *.corp.internal, 10.8.0.0/16 ")
    for host in ("db", "git.corp.internal", "10.8.0.2"):
        assert workspace_loader.validate_git_url(f"git@{host}:repo")
        assert workspace_loader.validate_git_url(f"https://{host}/repo") == (
            setting == "GIT_ALLOWED_HOSTS"
        )
    for host in ("evildb", "git.other.internal", "10.9.0.2"):
        assert not workspace_loader.validate_git_url(f"ssh://git@{host}/repo")


def test_internal_dns_name_with_cidr_exception_requires_every_answer_in_range(monkeypatch):
    monkeypatch.setattr(git_transport.settings, "GIT_ALLOWED_HOSTS", "10.8.0.0/16")
    records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.8.0.4", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: records)
    assert workspace_loader.validate_git_url("https://git.internal/repo")
    records.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.9.0.4", 443)))
    assert not workspace_loader.validate_git_url("https://git.internal/repo")


async def test_http_transport_pins_dns_and_preserves_host_and_tls(monkeypatch, public_git_dns):
    send = AsyncMock(return_value=httpx.Response(200, content=b"ok"))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    async with git_transport.git_http_client(1) as client:
        response = await client.get("https://git.example:8443/team/repo")
        request = send.await_args.args[0]
        assert (request.url.host, request.url.port) == ("93.184.216.34", 8443)
        assert request.headers["host"] == "git.example:8443"
        assert request.extensions["sni_hostname"] == "git.example"
        assert response.request.url.host == "git.example"
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda *a, **kw: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.2", 8443)),
            ],
        )
        with pytest.raises(ValueError):
            await client.get("https://git.example:8443/team/repo")
        send.assert_awaited_once()


@pytest.mark.parametrize(
    "url",
    [
        "git@127.0.0.1:repo",
        "ssh://git@169.254.169.254:22/repo",
        "ssh://git@8.8.8.8:65536/repo",
        "https://8.8.8.8/repo",
    ],
)
async def test_ssh_test_and_clone_reject_before_subprocess(url, tmp_path, monkeypatch):
    run = Mock(side_effect=AssertionError("unexpected subprocess"))
    monkeypatch.setattr(subprocess, "run", run)
    ops = git_ssh_service.GitSSHOperations
    db = AsyncMock()
    with pytest.raises(HTTPException) as denied:
        await ssh_keys.test_ssh_key(
            db=db,
            current_user=SimpleNamespace(id="owner"),
            test_request=ssh_keys.SSHKeyTestRequest(repo_url=url),
        )
    assert denied.value.status_code == 400
    db.execute.assert_not_awaited()
    assert not ops.test_ssh_key(url, "key")["success"]
    assert not ops.clone_repo_with_ssh(url, "key", str(tmp_path))["success"]
    run.assert_not_called()


def test_ssh_uses_validated_custom_port_user_and_identity(tmp_path, monkeypatch, mock_settings):
    url = "ssh://deploy@git.corp.internal:2222/group/repo"
    monkeypatch.setattr(git_transport.settings, "SSH_ALLOWED_HOSTS", "*.corp.internal")
    monkeypatch.setattr(mock_settings, "SSH_CONFIG_PATH", str(tmp_path / "ssh"))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 2222)),
        ],
    )
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "successfully authenticated", ""))
    monkeypatch.setattr(subprocess, "run", run)
    ops = git_ssh_service.GitSSHOperations
    assert ops.test_ssh_key(url, "key")["success"]
    cmd = run.call_args.args[0]
    assert cmd[cmd.index("-p") + 1] == "2222" and cmd[-1] == "deploy@git.corp.internal"
    assert "HostName=10.1.2.3" in cmd and "HostKeyAlias=[git.corp.internal]:2222" in cmd
    assert ops.clone_repo_with_ssh(url, "key", str(tmp_path), "main")["success"]
    assert run.call_args.args[0][-3:] == ["--", url, str(tmp_path)]
    assert "HostName=10.1.2.3" in shlex.split(run.call_args.kwargs["env"]["GIT_SSH_COMMAND"])


@pytest.mark.parametrize("scheme", ["https", "git"])
def test_clone_transport_connects_to_checked_ip(scheme, public_git_dns, monkeypatch):
    url = f"{scheme}://git.example/team/repo"
    run = Mock(return_value=subprocess.CompletedProcess([], 0))
    monkeypatch.setattr(subprocess, "run", run)
    git_ssh_service.run_git_clone(["git", "clone", url, "dest"], env={}, timeout=1)
    cmd, env = run.call_args.args[0], run.call_args.kwargs["env"]
    assert env["GIT_ALLOW_PROTOCOL"] == scheme and cmd[-3] == "--"
    if scheme == "https":
        assert "http.curloptResolve=git.example:443:93.184.216.34" in cmd and cmd[-2] == url
    else:
        assert cmd[-2] == "git://93.184.216.34:9418/team/repo"
        assert env["GIT_OVERRIDE_VIRTUAL_HOST"] == "git.example"


async def test_workspace_clone_options_end_before_remote_on_branch_and_fallback(
    public_git_dns, monkeypatch
):
    url = "https://git.example/team/repo"
    project = SimpleNamespace(
        source_type="repository", repository_type="other", repository_url=url, default_branch="main"
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0))
    commands = []

    def clone(args, **kwargs):
        commands.append(args)
        if "--branch" in args:
            return subprocess.CompletedProcess(args, 1, stderr="branch missing")
        (Path(args[-1]) / "README").touch()
        return subprocess.CompletedProcess(args, 0)

    task_id = str(uuid4())
    try:
        await workspace_loader.load_project_workspace(project, task_id, git_clone_fn=clone)
    finally:
        workspace_loader.cleanup_workspace(task_id)
    assert len(commands) == 3
    assert all(
        cmd[-3:-1] == ["--", url] and "http.followRedirects=false" in cmd for cmd in commands
    )


@pytest.mark.parametrize("provider", ["github", "gitlab", "gitea", "bitbucket", "other", "custom"])
async def test_all_project_repository_flows_validate_the_url(sessions, provider):
    bad = "file:///tmp/repository"
    async with sessions() as db:
        owner = await db.get(User, "owner")
        incoming = projects.ProjectCreate(name="new", repository_type=provider, repository_url=bad)
        with pytest.raises(HTTPException) as invalid:
            await projects.create_project(db=db, current_user=owner, project_in=incoming)
        assert invalid.value.status_code == 400
        project = Project(
            name="legacy", owner_id=owner.id, repository_type=provider, repository_url=bad
        )
        db.add(project)
        await db.commit()
        with pytest.raises(HTTPException) as invalid:
            await projects.update_project(
                project.id,
                db=db,
                current_user=owner,
                project_in=projects.ProjectUpdate(repository_url=bad),
            )
        assert invalid.value.status_code == 400
        pending = BackgroundTasks()
        for handler, args in (
            (projects.get_project_branches, ()),
            (projects.get_project_files, ()),
            (projects.scan_project, (pending,)),
        ):
            with pytest.raises(HTTPException) as invalid:
                await handler(project.id, *args, db=db, current_user=owner)
            assert invalid.value.status_code == 400
        assert not pending.tasks


async def test_branch_and_zip_info_require_owner_or_superuser(sessions):
    async with sessions() as db:
        project = Project(name="repo", owner_id="owner", repository_url="https://8.8.8.8/repo")
        db.add(project)
        await db.commit()
        for handler in (projects.get_project_branches, projects.get_project_zip_info):
            with pytest.raises(HTTPException) as denied:
                await handler(project.id, db, await db.get(User, "other"))
            assert denied.value.status_code == 403
            for user_id in ("admin", "owner"):
                assert await handler(project.id, db, await db.get(User, user_id))


@pytest.mark.parametrize(
    ("provider", "header", "prefix"),
    [
        ("github", "authorization", "Bearer "),
        ("gitlab", "private-token", ""),
        ("gitea", "authorization", "token "),
    ],
)
@pytest.mark.parametrize(
    ("user_id", "personal", "expected"),
    [
        ("owner", "", None),
        ("owner", "personal", "personal"),
        ("admin", "", "operator"),
        ("admin", "personal", "personal"),
    ],
)
async def test_token_isolation_through_branches_files_and_scans(
    sessions, monkeypatch, public_git_dns, provider, header, prefix, user_id, personal, expected
):
    origin = f"https://{provider}.com"
    if provider != "github":
        monkeypatch.setattr(repo_utils.settings, f"{provider.upper()}_ORIGIN", origin)
    monkeypatch.setattr(repo_utils.settings, f"{provider.upper()}_TOKEN", "operator")
    seen = []

    def respond(request):
        seen.append(request.headers.get(header))
        data = {"tree": []} if "git/trees/" in request.url.path else []
        return httpx.Response(200, json=data)

    monkeypatch.setattr(
        git_transport, "GitHTTPTransport", lambda **kw: httpx.MockTransport(respond)
    )
    config = {f"{provider}Token": personal}
    async with sessions() as db:
        user = await db.get(User, user_id)
        project = Project(
            name="repo",
            owner_id=user.id,
            repository_type=provider,
            repository_url=f"{origin}/org/repo",
        )
        db.add_all([project, UserConfig(user_id=user.id, other_config=json.dumps(config))])
        await db.commit()
        await projects.get_project_branches(project.id, db, user)
        await projects.get_project_files(project.id, db=db, current_user=user)
        task = AuditTask(project_id=project.id, created_by=user.id, task_type="repository")
        db.add(task)
        await db.commit()
        await scanner.scan_repo_task(task.id, sessions, {"otherConfig": config})
    assert seen == [prefix + expected if expected is not None else None] * 3


@pytest.mark.parametrize(("user_id", "expected"), [("owner", None), ("admin", "operator")])
async def test_agent_worker_uses_task_creators_credentials(
    sessions, monkeypatch, user_id, expected
):
    for provider in ("github", "gitlab", "gitea", "bitbucket", "gitblit"):
        monkeypatch.setattr(repo_utils.settings, f"{provider.upper()}_TOKEN", "operator")
        monkeypatch.setenv(f"{provider.upper()}_TOKEN", "operator")
    async with sessions() as db:
        project = Project(name="repo", owner_id=user_id, repository_url="https://8.8.8.8/repo")
        db.add_all(
            [project, UserConfig(user_id=user_id, other_config='{"gitlabToken":"personal"}')]
        )
        await db.flush()
        task = AgentTask(project_id=project.id, created_by=user_id)
        db.add(task)
        await db.commit()
    loader = AsyncMock(side_effect=ValueError("stop before audit"))
    await persistence.run_v2_task_worker(task.id, sessions, workspace_loader=loader)
    loader.assert_awaited_once()
    credentials = loader.await_args.kwargs
    assert (
        credentials["github_token"]
        == credentials["gitea_token"]
        == credentials["bitbucket_token"]
        == credentials["gitblit_token"]
        == expected
    )
    assert credentials["gitlab_token"] == "personal"


def zip_upload():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("main.py", "pass")
    data.seek(0)
    return UploadFile(data, filename="source.zip")


async def test_open_archive_stays_bound_to_the_authorized_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(zip_storage.settings, "ZIP_STORAGE_PATH", str(tmp_path / "attachments"))
    upload = tmp_path / "upload"
    upload.write_bytes(b"first owner's file")
    await zip_storage.save_project_zip("reused", str(upload), "old.zip", owner_id="first")
    async with zip_storage.open_project_zip("reused", "first") as old_file:
        with zip_storage.stage_project_zip_deletions(["reused"]):
            pass
        upload.write_bytes(b"second owner's file")
        await zip_storage.save_project_zip("reused", str(upload), "new.zip", owner_id="second")
        assert old_file.read() == b"first owner's file"
    with pytest.raises(FileNotFoundError):
        async with zip_storage.open_project_zip("reused", "first"):
            pytest.fail("opened another owner's attachment")


async def test_attachment_ownership_on_every_zip_read_and_write(sessions):
    async with sessions() as db:
        owner = await db.get(User, "owner")
        project = Project(name="zip", source_type="zip", owner_id=owner.id)
        db.add(project)
        await db.commit()
        await projects.upload_project_zip(project.id, zip_upload(), db, owner)
        meta_path = zip_storage.get_project_zip_meta_path(project.id)
        meta = json.loads(meta_path.read_text())
        assert meta["owner_id"] == owner.id
        assert await zip_storage.load_project_zip(project.id, "other") is None
        assert await zip_storage.get_project_zip_meta(project.id, "other") is None
        del meta["owner_id"]
        meta_path.write_text(json.dumps(meta))
        assert await zip_storage.load_project_zip(project.id) is None
        assert await zip_storage.get_project_zip_meta(project.id) is None
        admin = await db.get(User, "admin")
        assert (await projects.get_project_zip_info(project.id, db, admin))[
            "original_filename"
        ] == "source.zip"
        assert (await projects.get_project_files(project.id, db=db, current_user=owner))[0][
            "path"
        ] == "main.py"

        # The second upload path must stamp ownership too.
        pending = BackgroundTasks()
        await scan.scan_zip(pending, project.id, zip_upload(), None, db, owner)
        assert json.loads(meta_path.read_text())["owner_id"] == owner.id
        for bad_meta in ({**meta, "owner_id": "other"}, {**meta, "owner_id": None}, {}, None):
            if bad_meta is None:
                meta_path.unlink()
            else:
                meta_path.write_text(json.dumps(bad_meta))
            assert await projects.get_project_zip_info(project.id, db, admin) == {"has_file": False}
            assert await projects.get_project_files(project.id, db=db, current_user=owner) == []
            with pytest.raises(HTTPException) as denied:
                await scan.scan_stored_zip(project.id, BackgroundTasks(), db=db, current_user=owner)
            assert denied.value.status_code == 400
            task_id = str(uuid4())
            try:
                with pytest.raises(RuntimeError, match="ZIP"):
                    await workspace_loader.load_project_workspace(project, task_id)
            finally:
                workspace_loader.cleanup_workspace(task_id)
        # The upload was queued while authorized. Its worker must check again.
        args = pending.tasks[0].args
        await scan.process_zip_task(args[0], args[1], sessions, args[3])
        task = await db.get(AuditTask, args[0])
        assert task.status == "failed" and task.scanned_files == 0


def backup(owner_id, **data):
    payload = {"data": {"user": {"id": owner_id}, **data}}
    return UploadFile(io.BytesIO(json.dumps(payload).encode()), filename="backup.json")


async def test_clear_removes_all_owned_attachments_and_preserves_other_users(sessions, tmp_path):
    source = tmp_path / "upload"
    source.write_bytes(b"stored")
    async with sessions() as db:
        owner = await db.get(User, "owner")
        for project_id, source_type, user_id in (
            ("archive", "zip", "owner"),
            ("old", "repository", "owner"),
            ("keep", "zip", "other"),
        ):
            db.add(
                Project(id=project_id, name=project_id, source_type=source_type, owner_id=user_id)
            )
            await zip_storage.save_project_zip(
                project_id, str(source), "source.zip", owner_id=user_id
            )
        await db.commit()
        result = await database.clear_database(db, owner)
        assert result["deleted"]["projects"] == 2
        assert {p.name for p in zip_storage.get_zip_storage_path().iterdir()} == {
            "keep.zip",
            "keep.meta",
        }
        assert await db.get(Project, "keep") and await zip_storage.has_project_zip("keep", "other")


@pytest.mark.parametrize("orphan_owner", ["other", "owner", "legacy", "missing"])
async def test_import_cannot_reattach_disk_zip_but_keeps_existing_project_and_task_ids(
    sessions, tmp_path, orphan_owner
):
    source = tmp_path / "upload"
    source.write_bytes(b"private")
    async with sessions() as db:
        owner = await db.get(User, "owner")
        db.add(Project(id="existing", name="existing", source_type="zip", owner_id=owner.id))
        await db.commit()
        await zip_storage.save_project_zip("existing", str(source), "keep.zip", owner_id=owner.id)
        meta = await zip_storage.save_project_zip(
            "restored", str(source), "old.zip", owner_id=orphan_owner
        )
        path = zip_storage.get_project_zip_meta_path("restored")
        if orphan_owner == "legacy":
            del meta["owner_id"]
            path.write_text(json.dumps(meta))
        elif orphan_owner == "missing":
            path.unlink()
        payload = backup(
            owner.id,
            projects=[
                {"id": name, "name": name, "source_type": "zip"}
                for name in ("restored", "existing")
            ],
            tasks=[{"id": "task", "project_id": "restored", "task_type": "zip_upload"}],
        )
        result = await database.import_database(payload, db, owner)
        assert result["imported"]["projects"] == result["imported"]["tasks"] == 1
        assert (await db.get(AuditTask, "task")).project_id == "restored"
        assert await projects.get_project_zip_info("restored", db, owner) == {"has_file": False}
        assert {p.name for p in zip_storage.get_zip_storage_path().iterdir()} == {
            "existing.zip",
            "existing.meta",
        }


async def test_clear_restores_attachment_if_database_commit_fails(sessions, monkeypatch):
    async with sessions() as db:
        owner = await db.get(User, "owner")
        db.add(Project(id="retain", name="retain", owner_id=owner.id, source_type="zip"))
        await db.commit()
        await projects.upload_project_zip("retain", zip_upload(), db, owner)
        monkeypatch.setattr(db, "commit", AsyncMock(side_effect=RuntimeError("commit failed")))
        with pytest.raises(HTTPException):
            await database.clear_database(db, owner)
        assert await db.get(Project, "retain") and await zip_storage.has_project_zip(
            "retain", "owner"
        )


async def test_import_preserves_another_projects_archive_across_filename_case(sessions):
    async with sessions() as db:
        owner = await db.get(User, "owner")
        other = await db.get(User, "other")
        db.add(Project(id="Existing", name="original", owner_id=other.id, source_type="zip"))
        await db.commit()
        await projects.upload_project_zip("Existing", zip_upload(), db, other)
        aliases = zip_storage.get_project_zip_path("existing").exists()
        payload = backup(
            owner.id,
            projects=[{"id": "existing", "name": "import", "source_type": "zip"}],
            tasks=[{"id": "task", "project_id": "existing", "task_type": "zip_upload"}],
        )
        await database.import_database(payload, db, owner)
        imported_id = (await db.get(AuditTask, "task")).project_id
        assert (imported_id != "existing") == aliases
        assert await projects.get_project_zip_info(imported_id, db, owner) == {"has_file": False}
        assert await zip_storage.has_project_zip("Existing", other.id)
