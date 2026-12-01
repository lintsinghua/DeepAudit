import asyncio
import json
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import uuid4

import docker
import pytest
from docker.errors import DockerException, ImageNotFound, NotFound

from app.services.audit_engine.sandbox import (
    LocalProcessSandbox,
    PersistentSandbox,
    SandboxImageRouter,
    SandboxProfile,
    SandboxSpec,
    cleanup_orphaned_containers,
)


@pytest.mark.parametrize(
    ("languages", "mode", "profile"),
    [
        (["Python", "typescript"], "standard", SandboxProfile.BASE),
        ([], "standard", SandboxProfile.BASE),
        (["Rust", " JAVA "], "standard", SandboxProfile.JVM_GO),
        (["kotlin"], "standard", SandboxProfile.JVM_GO),
        (["Go"], "standard", SandboxProfile.JVM_GO),
        (["c", "cpp", "rust"], "standard", SandboxProfile.NATIVE),
        (["C++"], "standard", SandboxProfile.NATIVE),
        (["java"], "deep_codeql", SandboxProfile.DEEP),
        (["go"], "deep_joern", SandboxProfile.DEEP),
    ],
)
def test_router_prefers_local_image(languages, mode, profile):
    client = MagicMock()
    selection = SandboxImageRouter(client).route(languages, mode)
    assert (selection.profile, selection.image, selection.fallback_notice) == (
        profile,
        profile.image,
        None,
    )
    if profile != SandboxProfile.BASE:
        client.images.get.assert_called_once_with(profile.image)
    client.images.pull.assert_not_called()


@pytest.mark.parametrize(
    ("languages", "mode", "preferred"),
    [
        (["go"], "standard", SandboxProfile.JVM_GO),
        (["rust"], "standard", SandboxProfile.NATIVE),
        ([], "deep_joern", SandboxProfile.DEEP),
    ],
)
def test_router_fallback_names_the_extension(languages, mode, preferred, monkeypatch):
    monkeypatch.delenv("SANDBOX_IMAGE", raising=False)
    client = MagicMock()
    client.images.get.side_effect = ImageNotFound("missing")
    selection = SandboxImageRouter(client).route(languages, mode)
    assert selection.profile == SandboxProfile.BASE
    assert selection.image == "deepaudit/sandbox-base:latest"
    assert preferred.image in selection.fallback_notice
    assert "pull" in selection.fallback_notice.lower()
    client.images.pull.assert_not_called()


def test_sandbox_image_override_applies_only_to_base(monkeypatch):
    image = "ghcr.io/example/deepaudit-sandbox-base:v1.2.3"
    monkeypatch.setenv("SANDBOX_IMAGE", image)
    assert SandboxSpec(task_id="base").image == image
    client = MagicMock()
    client.images.get.side_effect = ImageNotFound("missing")
    selection = SandboxImageRouter(client).route(["go"])
    assert selection.image == image
    client.images.get.assert_called_once_with("deepaudit/sandbox-jvm-go:latest")


def test_router_reports_daemon_errors():
    client = MagicMock()
    client.images.get.side_effect = DockerException("unavailable")
    with pytest.raises(DockerException, match="unavailable"):
        SandboxImageRouter(client).route(["go"])


@pytest.mark.parametrize("path", ["../escape", "a/../b", "/tmp/out", r"..\out", "", "."])
async def test_invalid_work_paths_are_rejected_before_docker_access(path):
    sandbox = PersistentSandbox(SandboxSpec(task_id="paths"), client=MagicMock())
    with pytest.raises(ValueError):
        await sandbox.write_work_file(path, b"invalid")
    with pytest.raises(ValueError):
        await sandbox.read_work_file(path)


async def test_local_test_double(tmp_path):
    (tmp_path / "source.txt").write_text("fixture")
    async with LocalProcessSandbox(tmp_path) as sandbox:
        read = await sandbox.exec(["cat", "source.txt"])
        assert (read.exit_code, read.stdout) == (0, "fixture")
        await sandbox.write_work_file("nested/data", b"\xff\x00")
        assert await sandbox.read_work_file("nested/data") == b"\xff\x00"
        result = await sandbox.exec(
            'printf "%s" "$VALUE"; printf err >&2; exit 7', workdir="/work", env={"VALUE": "local"}
        )
        assert (result.exit_code, result.stdout, result.stderr) == (7, "local", "err")
        assert (await sandbox.exec(["printf", "123456"], max_output_bytes=3)).truncated
        timed = await sandbox.exec(
            [sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.1
        )
        assert timed.timed_out
        await sandbox.exec(["ln", "-s", "/tmp", "link"], workdir="/work")
        with pytest.raises(ValueError):
            await sandbox.write_work_file("link/file", b"bad")
        with pytest.raises(ValueError):
            await sandbox.read_work_file("link")
    await sandbox.close()
    assert not (tmp_path / "nested").exists()


async def test_cancel_during_upload_removes_partial_container(tmp_path):
    client = MagicMock()
    container = client.containers.create.return_value
    started, resume = threading.Event(), threading.Event()

    def upload(*args):
        started.set()
        assert resume.wait(5)
        return True

    container.put_archive.side_effect = upload
    container.exec_run.return_value = (0, b"")
    sandbox = PersistentSandbox(SandboxSpec(task_id="cancel-start"), client=client)
    launch = asyncio.create_task(sandbox.start(tmp_path))
    assert await asyncio.to_thread(started.wait, 3)
    launch.cancel()
    resume.set()
    with pytest.raises(asyncio.CancelledError):
        await launch
    container.remove.assert_called_once_with(force=True, v=True)
    await sandbox.close()
    client.close.assert_not_called()


async def test_orphan_cleanup_filters_by_label_age_and_active_ownership():
    now = datetime.now(UTC)
    client = MagicMock()
    old, fresh, active = (MagicMock() for _ in range(3))
    for container, age, task in [(old, 3600, "gone"), (fresh, 5, "new"), (active, 3600, "live")]:
        container.attrs = {"Created": (now - timedelta(seconds=age)).isoformat()}
        container.labels = {"deepaudit.managed": "true", "deepaudit.task_id": task}
    client.containers.list.return_value = [old, fresh, active]
    assert await cleanup_orphaned_containers(600, client=client, active_task_ids={"live"}) == 1
    client.containers.list.assert_called_once_with(
        all=True, filters={"label": "deepaudit.managed=true"}
    )
    old.remove.assert_called_once_with(force=True, v=True)
    fresh.remove.assert_not_called()
    active.remove.assert_not_called()


@pytest.fixture(scope="module")
def docker_client():
    try:
        client = docker.from_env()
    except DockerException as exc:
        pytest.skip(f"Docker daemon unavailable: {exc}")
    try:
        try:
            client.images.get(SandboxProfile.BASE.image)
        except ImageNotFound:
            pytest.skip(f"Build {SandboxProfile.BASE.image} to run Docker integration tests")
        yield client
    finally:
        client.close()


@pytest.fixture
async def running_sandbox(tmp_path, docker_client):
    project = tmp_path / "repo"
    project.mkdir()
    (project / "sample.py").write_text(
        "def answer(value):\n    return value\n\nprint(answer(42))\n"
    )
    for ignored in (".git", "node_modules", "__pycache__", "generated"):
        (project / ignored).mkdir()
        (project / ignored / "ignored.txt").write_text("ignored")
    (project / "link").symlink_to(tmp_path)
    with (project / "large.bin").open("wb") as binary:
        binary.truncate(9 * 1024 * 1024)
    task = uuid4().hex
    spec = SandboxSpec(
        task_id=task, exclude_patterns=["generated"], labels={"deepaudit.managed": "false"}
    )
    sandbox = PersistentSandbox(spec, project, client=docker_client)
    filters = {"label": f"deepaudit.task_id={task}"}
    try:
        async with sandbox:
            (container,) = docker_client.containers.list(filters=filters)
            (volume,) = [
                m["Name"] for m in container.attrs["Mounts"] if m["Destination"] == "/workspace"
            ]
            yield sandbox, container
    finally:
        await sandbox.close()
        assert docker_client.containers.list(all=True, filters=filters) == []
    with pytest.raises(NotFound):
        docker_client.volumes.get(volume)


async def test_docker_upload_permissions_and_persistent_tools(running_sandbox):
    sandbox, container = running_sandbox
    config, host = container.attrs["Config"], container.attrs["HostConfig"]
    assert config["User"] == "1000:1000" and config["Cmd"] == ["sleep", "infinity"]
    assert config["Labels"]["deepaudit.managed"] == "true"
    assert host["NetworkMode"] == "none" and host["CapDrop"] == ["ALL"]
    assert "no-new-privileges:true" in host["SecurityOpt"]
    assert (host["Memory"], host["NanoCpus"], host["PidsLimit"]) == (1024**3, 2_000_000_000, 256)
    listing = await sandbox.exec(["ls", "-A"])
    assert listing.stdout.splitlines() == ["sample.py"]
    assert (
        await sandbox.exec(["stat", "-c", "%a:%u", "/workspace", "sample.py"])
    ).stdout.splitlines() == [
        "555:0",
        "444:0",
    ]
    for cmd in [
        ["touch", "new"],
        ["chmod", "u+w", "sample.py"],
        ["chmod", "u+w", "/workspace"],
        ["rm", "sample.py"],
        "echo changed >>sample.py",
    ]:
        assert (await sandbox.exec(cmd)).exit_code != 0
    assert not (await sandbox.exec(["touch", "/work/marker"])).exit_code
    started = time.monotonic()
    for _ in range(3):
        result = await sandbox.exec(["rg", "-n", "print", "sample.py"])
        assert result.exit_code == 0 and "4:print(answer(42))" in result.stdout
    assert time.monotonic() - started < 5
    ast = await sandbox.exec(
        ["ast-grep", "run", "--lang", "python", "--pattern", "print($A)", "sample.py"]
    )
    assert ast.exit_code == 0 and "print(answer(42))" in ast.stdout, ast
    scan = await sandbox.exec(
        # The bundled native CLI loads the full rule directory within the 1 GiB limit.
        [
            "semgrep",
            "scan",
            "--experimental",
            "--metrics=off",
            "--no-git-ignore",
            "--quiet",
            "--json",
            "--jobs=1",
            "--config",
            "/opt/rules/semgrep/python",
            "sample.py",
        ],
        timeout=90,
    )
    assert scan.exit_code == 0 and not scan.truncated, scan.stderr
    report = json.loads(scan.stdout)
    assert report["errors"] == [] and report["paths"]["scanned"] == ["sample.py"]
    assert (await sandbox.exec(["test", "-f", "/work/marker"])).exit_code == 0


async def test_docker_binary_files_symlinks_argv_and_bounded_output(running_sandbox):
    sandbox, _ = running_sandbox
    payload = bytes(range(256)) * 2048
    await sandbox.write_work_file("nested/binary", payload)
    assert await sandbox.read_work_file("nested/binary") == payload
    await sandbox.write_work_file("nested/binary", "shorter")
    assert (await sandbox.exec(["cat", "nested/binary"], workdir="/work")).stdout == "shorter"
    with pytest.raises(FileNotFoundError):
        await sandbox.read_work_file("missing")
    await sandbox.exec(["ln", "-s", "/tmp", "/work/link"])
    await sandbox.exec(["ln", "-s", "/etc/hostname", "/work/leaf"])
    for path in ("link/file", "leaf"):
        with pytest.raises(ValueError):
            await sandbox.write_work_file(path, "bad")
        with pytest.raises(ValueError):
            await sandbox.read_work_file(path)
    literal = "$(printf expanded); *"
    assert (await sandbox.exec(["printf", "%s", literal])).stdout == literal
    result = await sandbox.exec(
        'printf "%s" "$TEST_VALUE"; printf err >&2; exit 7', env={"TEST_VALUE": "ok"}
    )
    assert (result.exit_code, result.stdout, result.stderr, result.timed_out) == (
        7,
        "ok",
        "err",
        False,
    )
    flood = await sandbox.exec(
        ["python", "-c", "import sys; print('x'*3000000); sys.stderr.write('y'*10000)"],
        max_output_bytes=17,
    )
    assert flood.exit_code == 0 and flood.truncated and len(flood.stdout + flood.stderr) == 17
    assert (await sandbox.exec(["sh", "-c", "exit 124"])).timed_out is False


async def test_docker_timeout_and_cancellation_kill_children_only(running_sandbox):
    sandbox, _ = running_sandbox
    sibling = asyncio.create_task(sandbox.exec("sleep 1; printf completed", timeout=10))
    script = "setsid sleep 30 & child=$!; echo $child > /work/child; printf started; wait"
    failed = await sandbox.exec(script, timeout=0.6)
    assert failed.timed_out and failed.exit_code == 124 and failed.stdout == "started"
    assert failed.duration_ms < 5000
    assert (await sibling).stdout == "completed"

    async def assert_child_reaped(file):
        pid = (await sandbox.read_work_file(file)).decode().strip()
        assert pid.isdigit()
        for _ in range(20):
            if (await sandbox.exec(["test", "-e", f"/proc/{pid}"])).exit_code != 0:
                return
            await asyncio.sleep(0.03)
        pytest.fail(f"Child {pid} survived exec termination")

    await assert_child_reaped("child")
    pending = asyncio.create_task(sandbox.exec(script.replace("/work/child", "/work/second")))
    async with asyncio.timeout(5):
        while (await sandbox.exec(["test", "-s", "/work/second"])).exit_code:
            await asyncio.sleep(0.02)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    await assert_child_reaped("second")
    assert (await sandbox.exec(["echo", "alive"])).stdout == "alive\n"


async def test_read_only_root_supports_archive_upload(tmp_path, docker_client):
    (tmp_path / "README").write_text("local")
    spec = SandboxSpec(task_id=uuid4().hex, read_only_root=True)
    async with PersistentSandbox(spec, tmp_path, client=docker_client) as sandbox:
        assert (await sandbox.exec(["cat", "README"])).stdout == "local"
        await sandbox.write_work_file("note", "ok")
        assert (await sandbox.exec(["touch", "/tmp/alive"])).exit_code == 0


async def test_shared_volume_exposes_only_the_project(tmp_path, docker_client):
    project = tmp_path / "one"
    project.mkdir()
    name = f"deepaudit-test-{uuid4().hex}"
    volume = docker_client.volumes.create(name)
    try:
        docker_client.containers.run(
            SandboxProfile.BASE.image,
            ["sh", "-c", "mkdir /shared/one /shared/two; echo shared >/shared/one/src"],
            user="0:0",
            network_mode="none",
            remove=True,
            volumes={name: {"bind": "/shared", "mode": "rw"}},
        )
        spec = SandboxSpec(
            task_id=uuid4().hex, workspace_volume=name, workspace_volume_root=tmp_path
        )
        async with PersistentSandbox(spec, project, client=docker_client) as sandbox:
            assert (await sandbox.exec(["ls", "-A"])).stdout == "src\n"
            assert (await sandbox.exec(["cat", "src"])).stdout == "shared\n"
            assert (await sandbox.exec(["touch", "new"])).exit_code != 0
            await sandbox.write_work_file("copy", "ok")
        assert docker_client.volumes.get(name).name == name
    finally:
        volume.remove()
