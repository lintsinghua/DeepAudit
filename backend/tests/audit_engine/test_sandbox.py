import asyncio
import json
import socket
import struct
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from app.services.audit_engine.sandbox import (
    LocalProcessSandbox,
    PersistentSandbox,
    SandboxImageRouter,
    SandboxProfile,
    SandboxSpec,
    cleanup_orphaned_containers,
)
from app.services.audit_engine.sandbox import (
    manager as sandbox_manager,
)
from docker.errors import DockerException, ImageNotFound, NotFound

import docker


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


@pytest.mark.parametrize(
    ("base", "language", "mode", "expected"),
    [
        (None, "java", "standard", "ghcr.io/lintsinghua/deepaudit-sandbox:jvm-go-latest"),
        (
            "ghcr.io/org/deepaudit-sandbox:v5",
            "rust",
            "standard",
            "ghcr.io/org/deepaudit-sandbox:native-v5",
        ),
        (
            "ghcr.nju.edu.cn/org/deepaudit-sandbox:dev",
            "java",
            "deep_joern",
            "ghcr.nju.edu.cn/org/deepaudit-sandbox:deep-dev",
        ),
    ],
)
def test_router_uses_pre_pulled_extension(base, language, mode, expected, monkeypatch):
    if base:
        monkeypatch.setenv("SANDBOX_IMAGE", base)
    else:
        monkeypatch.delenv("SANDBOX_IMAGE", raising=False)
    client = MagicMock()
    client.images.get.side_effect = [ImageNotFound("missing"), MagicMock()]
    selection = SandboxImageRouter(client).route([language], mode)
    client.images.get.assert_called_with(expected)
    assert selection.image == expected
    assert selection.fallback_notice is None
    client.images.pull.assert_not_called()


def test_codeql_never_selects_published_joern_only_image(monkeypatch):
    monkeypatch.delenv("SANDBOX_IMAGE", raising=False)
    client = MagicMock()
    client.images.get.side_effect = ImageNotFound("missing")
    selection = SandboxImageRouter(client).route(["java"], "deep_codeql")
    client.images.get.assert_called_once_with(SandboxProfile.DEEP.image)
    assert selection.profile == SandboxProfile.BASE
    assert "--with-codeql" in selection.fallback_notice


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


def _docker_frame(channel: int, payload: bytes) -> bytes:
    return struct.pack(">BxxxL", channel, len(payload)) + payload


def _upgrade_headers() -> bytes:
    return (
        b"HTTP/1.1 101 UPGRADED\r\n"
        b"Content-Type: application/vnd.docker.raw-stream\r\n"
        b"Connection: Upgrade\r\n"
        b"Upgrade: tcp\r\n"
        b"\r\n"
    )


def _read_http_request(conn: socket.socket) -> None:
    data = bytearray()
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            return
        data.extend(chunk)
    head, _, body = bytes(data).partition(b"\r\n\r\n")
    content_length = 0
    for line in head.decode("latin1").splitlines()[1:]:
        name, _, value = line.partition(":")
        if name.lower() == "content-length":
            content_length = int(value.strip())
            break
    remaining = content_length - len(body)
    while remaining > 0:
        chunk = conn.recv(remaining)
        if not chunk:
            return
        remaining -= len(chunk)


async def test_exec_and_work_io_recover_frames_buffered_with_upgrade_headers():
    with tempfile.TemporaryDirectory(prefix="da-sock-", dir="/tmp") as sock_dir:
        sock_path = str(Path(sock_dir) / "d.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(sock_path)
        server.listen(4)
        errors: list[BaseException] = []

        def serve() -> None:
            try:
                # 1. exec(): 101 headers + full stdout frame + split stderr frame header in one read.
                conn, _ = server.accept()
                with conn:
                    _read_http_request(conn)
                    trailing = _docker_frame(2, b"done")
                    conn.sendall(_upgrade_headers() + _docker_frame(1, b"started") + trailing[:3])
                    assert conn.recv(1) == b""
                    conn.sendall(trailing[3:])

                # 2. read_work_file(): 101 headers + full file payload in one read.
                conn, _ = server.accept()
                with conn:
                    _read_http_request(conn)
                    conn.sendall(_upgrade_headers() + _docker_frame(1, b"payload-bytes"))
            except BaseException as exc:  # pragma: no cover - surfaced by assertion below
                errors.append(exc)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        api = docker.APIClient(base_url=f"unix://{sock_path}", version="1.41")
        try:
            api.exec_create = MagicMock(side_effect=[{"Id": "exec-1"}, {"Id": "exec-2"}])
            api.exec_inspect = MagicMock(
                side_effect=[
                    {"Running": False, "ExitCode": 124},
                    {"Running": False, "ExitCode": 0},
                ]
            )
            client = MagicMock(api=api)
            container = MagicMock(id="container-1", client=client)
            sandbox = PersistentSandbox(SandboxSpec(task_id="buffered-frames"), client=client)
            sandbox._container = container

            failed = await sandbox.exec("printf started; sleep 30", timeout=0.15)
            assert (failed.timed_out, failed.exit_code, failed.stdout, failed.stderr) == (
                True,
                124,
                "started",
                "done",
            )
            assert await sandbox.read_work_file("note.txt") == b"payload-bytes"
        finally:
            api.close()
            thread.join(timeout=5)
            server.close()
        assert errors == []


async def test_exec_timeout_starts_after_docker_attach():
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    saw_shutdown = threading.Event()

    def serve() -> None:
        with s2:
            time.sleep(0.05)
            s2.sendall(_docker_frame(1, b"started"))
            if s2.recv(1) == b"":
                saw_shutdown.set()

    def slow_exec_start(exec_id: str, *, socket: bool):
        assert socket is True
        time.sleep(0.25)
        threading.Thread(target=serve, daemon=True).start()
        return s1.makefile("rb", buffering=0)

    api = MagicMock()
    api.exec_create.return_value = {"Id": "exec-slow"}
    api.exec_start.side_effect = slow_exec_start
    api.exec_inspect.return_value = {"Running": False, "ExitCode": 124}
    client = MagicMock(api=api)
    container = MagicMock(id="container-slow", client=client)
    sandbox = PersistentSandbox(SandboxSpec(task_id="slow-attach"), client=client)
    sandbox._container = container

    failed = await sandbox.exec("printf started; sleep 30", timeout=0.15)
    assert saw_shutdown.wait(timeout=2)
    assert (failed.timed_out, failed.exit_code, failed.stdout) == (True, 124, "started")
    container.remove.assert_not_called()


async def test_exec_connect_timeout_closes_stalled_container(monkeypatch):
    monkeypatch.setattr(sandbox_manager, "_CONNECT_TIMEOUT_FLOOR", 0.1)
    release = threading.Event()

    def stalled_exec_start(*args, **kwargs):
        release.wait(timeout=5)
        raise RuntimeError("daemon stalled")

    api = MagicMock()
    api.exec_create.return_value = {"Id": "exec-stalled"}
    api.exec_start.side_effect = stalled_exec_start
    client = MagicMock(api=api)
    container = MagicMock(id="container-stalled", client=client)
    container.remove.side_effect = lambda **kwargs: release.set()
    sandbox = PersistentSandbox(SandboxSpec(task_id="stalled-attach"), client=client)
    sandbox._container = container

    failed = await sandbox.exec("echo hi", timeout=0.05)
    assert (failed.timed_out, failed.exit_code) == (True, 124)
    container.remove.assert_called_once_with(force=True, v=True)
    assert sandbox._container is None


async def test_exec_cancel_before_docker_attach_sends_shutdown():
    s1, s2 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    started, release, saw_shutdown = threading.Event(), threading.Event(), threading.Event()

    def serve() -> None:
        with s2:
            if s2.recv(1) == b"":
                saw_shutdown.set()

    def delayed_exec_start(exec_id: str, *, socket: bool):
        assert socket is True
        started.set()
        assert release.wait(timeout=5)
        threading.Thread(target=serve, daemon=True).start()
        return s1.makefile("rb", buffering=0)

    api = MagicMock()
    api.exec_create.return_value = {"Id": "exec-cancel"}
    api.exec_start.side_effect = delayed_exec_start
    api.exec_inspect.return_value = {"Running": False, "ExitCode": 124}
    client = MagicMock(api=api)
    container = MagicMock(id="container-cancel", client=client)
    sandbox = PersistentSandbox(SandboxSpec(task_id="cancel-before-attach"), client=client)
    sandbox._container = container

    pending = asyncio.create_task(sandbox.exec("sleep 30", timeout=5))
    assert await asyncio.to_thread(started.wait, 3)
    pending.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert saw_shutdown.wait(timeout=2)
    container.remove.assert_not_called()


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
    sibling = asyncio.create_task(sandbox.exec("sleep 2.5; printf completed", timeout=10))
    script = "setsid sleep 30 & child=$!; echo $child > /work/child; printf started; wait"
    failed = await sandbox.exec(script, timeout=1.5)
    assert failed.timed_out and failed.exit_code == 124 and failed.stdout == "started"
    assert failed.duration_ms < 10_000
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
    async with asyncio.timeout(10):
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
