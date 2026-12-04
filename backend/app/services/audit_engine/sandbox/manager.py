import asyncio
import hashlib
import io
import math
import os
import signal
import socket
import ssl
import struct
import tarfile
import tempfile
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, Self, runtime_checkable

from docker.errors import NotFound
from docker.models.containers import Container
from docker.types import Mount
from docker.utils import socket as docker_socket
from docker.utils.socket import STDERR, frames_iter

import docker

from . import _exec_supervisor, _work_files
from ._workspace import project_archive
from .models import ExecResult, SandboxSpec

_SUPERVISOR_SCRIPT = Path(_exec_supervisor.__file__).read_text(encoding="utf-8")
_WORK_FILES_SCRIPT = Path(_work_files.__file__).read_text(encoding="utf-8")
_CONNECT_TIMEOUT_FLOOR = 5.0


@runtime_checkable
class SandboxProtocol(Protocol):
    async def start(self, project_root: Path) -> None: ...
    async def exec(
        self,
        cmd: list[str] | str,
        workdir: str = "/workspace",
        timeout: float = 60.0,
        env: dict[str, str] | None = None,
        max_output_bytes: int = 512_000,
    ) -> ExecResult: ...
    async def write_work_file(self, rel_path: str, content: str | bytes) -> None: ...
    async def read_work_file(self, rel_path: str) -> bytes: ...
    async def close(self) -> None: ...
    async def __aenter__(self) -> Self: ...
    async def __aexit__(self, *exc) -> None: ...


def _argv(cmd: list[str] | str, timeout: float, max_output_bytes: int) -> list[str]:
    if not math.isfinite(timeout) or timeout <= 0 or max_output_bytes < 0:
        raise ValueError("Expected a positive timeout and a nonnegative output limit")
    args = ["/bin/sh", "-c", cmd] if isinstance(cmd, str) else cmd
    if not args or not args[0] or any(not isinstance(arg, str) or "\0" in arg for arg in args):
        raise ValueError("Expected a nonempty command with valid arguments")
    return args


class _Output:
    def __init__(self, limit: int):
        self.remaining = limit
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.truncated = False
        self.started = time.monotonic()

    def append(self, dest: bytearray, data: bytes) -> None:
        count = min(self.remaining, len(data))
        dest.extend(data[:count])
        self.remaining -= count
        self.truncated |= count < len(data)

    def result(self, exit_code: int, timed_out: bool) -> ExecResult:
        return ExecResult(
            exit_code=exit_code,
            stdout=self.stdout.decode(errors="replace"),
            stderr=self.stderr.decode(errors="replace"),
            duration_ms=round((time.monotonic() - self.started) * 1000),
            timed_out=timed_out,
            truncated=self.truncated,
        )


def _remove(container: Container) -> None:
    with suppress(NotFound):
        container.remove(force=True, v=True)


def _exit_code(container: Container, exec_id: str) -> int:
    state = container.client.api.exec_inspect(exec_id)
    while state["Running"]:
        time.sleep(0.01)
        state = container.client.api.exec_inspect(exec_id)
    return state["ExitCode"]


def _drain_buffered_stream(stream) -> bytes:
    """Recover bytes http.client buffered past the HTTP 101 Upgrade headers."""
    response = getattr(stream, "_response", None)
    fp = getattr(getattr(getattr(response, "raw", None), "_fp", None), "fp", None)
    if not isinstance(fp, io.BufferedReader) or fp.closed:
        return b""
    raw = getattr(fp, "raw", None)
    sock = getattr(stream, "_sock", stream)
    if raw is not stream and getattr(raw, "_sock", None) is not sock:
        return b""
    if not hasattr(sock, "gettimeout") or not hasattr(sock, "setblocking"):
        return b""
    timeout = sock.gettimeout()
    try:
        sock.setblocking(False)
        try:
            return fp.read1() or b""
        except (BlockingIOError, ssl.SSLWantReadError, OSError):
            return b""
    finally:
        with suppress(OSError):
            sock.settimeout(timeout)


def _iter_exec_frames(stream, prefetched: bytes = b"") -> Iterator[tuple[int, bytes]]:
    """Yield multiplexed Docker exec frames without losing pre-buffered bytes."""
    if not prefetched:
        yield from frames_iter(stream, tty=False)
        return

    pending = bytearray(prefetched)

    def read_exact(count: int) -> bytes | None:
        while len(pending) < count:
            chunk = docker_socket.read(stream, count - len(pending))
            if chunk is None:
                continue
            if not chunk:
                return None
            pending.extend(chunk)
        data = bytes(pending[:count])
        del pending[:count]
        return data

    while True:
        header = read_exact(8)
        if header is None:
            return
        channel, remaining = struct.unpack(">BxxxL", header)
        while remaining > 0:
            if pending:
                take = min(remaining, len(pending))
                chunk = bytes(pending[:take])
                del pending[:take]
            else:
                chunk = docker_socket.read(stream, min(remaining, 65536))
                if chunk is None:
                    continue
                if not chunk:
                    return
            remaining -= len(chunk)
            yield channel, chunk


class PersistentSandbox:
    def __init__(
        self,
        spec: SandboxSpec,
        project_root: Path | None = None,
        *,
        client: docker.DockerClient | None = None,
    ):
        self.spec = spec.model_copy(deep=True)
        self._root = project_root
        self._client = client
        self._owns_client = client is None
        self._container: Container | None = None
        self._lifecycle = asyncio.Lock()

    async def __aenter__(self) -> Self:
        if self._root is not None:
            await self.start(self._root)
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    def _create(self, root: Path) -> None:
        spec = self.spec
        client = self._client = self._client or docker.from_env()
        if bool(spec.workspace_volume) != bool(spec.workspace_volume_root):
            raise ValueError("Configure both workspace_volume and workspace_volume_root")
        mount = Mount(
            "/workspace",
            spec.workspace_volume or "",
            no_copy=True,
            read_only=bool(spec.workspace_volume),
        )
        if spec.workspace_volume:
            subpath = root.relative_to(spec.workspace_volume_root.resolve(strict=True)).as_posix()
            if subpath == ".":
                raise ValueError("A shared workspace volume requires a project subdirectory")
            client.volumes.get(spec.workspace_volume)
            mount["VolumeOptions"]["Subpath"] = subpath

        # A cancelled run can still be tearing down its container when a peer resumes.
        key = spec.labels.get("deepaudit.run_id") or spec.task_id
        task_key = hashlib.sha256(key.encode()).hexdigest()[:32]
        container = self._container = client.containers.create(
            spec.image,
            ["sleep", "infinity"],
            name=f"deepaudit-task-{task_key}",
            detach=True,
            init=True,
            network_mode=spec.network_mode,
            user="1000:1000",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            mem_limit=spec.memory_limit,
            nano_cpus=int(spec.cpu_limit * 1_000_000_000),
            pids_limit=spec.pids_limit,
            read_only=spec.read_only_root,
            labels={**spec.labels, "deepaudit.managed": "true", "deepaudit.task_id": spec.task_id},
            mounts=[mount],
            working_dir="/workspace",
            tmpfs={
                "/work": "rw,nosuid,nodev,mode=0700,uid=1000,gid=1000",
                "/tmp": "rw,nosuid,nodev,mode=1777",
                "/home/sandbox": "rw,nosuid,nodev,mode=0700,uid=1000,gid=1000",
            },
        )
        if spec.workspace_volume:
            # Older daemons can silently discard unknown mount options.
            actual = container.attrs["HostConfig"]["Mounts"][0]
            if actual.get("VolumeOptions", {}).get("Subpath") != subpath or not actual["ReadOnly"]:
                raise RuntimeError("Docker did not accept the read-only project subdirectory mount")
        container.start()
        if not spec.workspace_volume:
            with project_archive(root, spec.exclude_patterns) as archive:
                if not container.put_archive("/workspace", archive):
                    raise RuntimeError("Docker failed to upload the project archive")
            # The mount point itself can retain its original mode after tar extraction.
            status, error = container.exec_run(["chmod", "0555", "/workspace"], user="0:0")
            if status != 0:
                raise RuntimeError(f"Could not seal /workspace: {error!r}")

    async def start(self, project_root: Path) -> None:
        root = Path(project_root).resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        async with self._lifecycle:
            if self._container is not None:
                if self._root != root:
                    raise RuntimeError("This task already has a different workspace")
                return
            job = asyncio.create_task(asyncio.to_thread(self._create, root))
            try:
                await asyncio.shield(job)
            except BaseException:
                # to_thread may still be creating the container after cancellation.
                try:
                    await job
                finally:
                    await asyncio.to_thread(self._close)
                raise
            self._root = root

    async def _running(self) -> Container:
        async with self._lifecycle:
            if self._container is None:
                raise RuntimeError("Sandbox has not been started")
            return self._container

    @staticmethod
    def _run(
        container: Container,
        argv: list[str],
        workdir: str,
        env: dict[str, str] | None,
        output: _Output,
        connected: Callable[[socket.socket], None],
        timeout: float,
    ) -> int:
        command = [
            "/usr/local/bin/python",
            "-I",
            "-S",
            "-c",
            _SUPERVISOR_SCRIPT,
            str(timeout + 2),
            *argv,
        ]
        api = container.client.api
        exec_id = api.exec_create(
            container.id, command, user="1000:1000", stdin=True, workdir=workdir, environment=env
        )["Id"]
        with closing(api.exec_start(exec_id, socket=True)) as stream:
            prefetched = _drain_buffered_stream(stream)
            connected(getattr(stream, "_sock", stream))
            for channel, chunk in _iter_exec_frames(stream, prefetched):
                output.append(output.stderr if channel == STDERR else output.stdout, chunk)
        return _exit_code(container, exec_id)

    async def exec(
        self,
        cmd: list[str] | str,
        workdir: str = "/workspace",
        timeout: float = 60.0,
        env: dict[str, str] | None = None,
        max_output_bytes: int = 512_000,
    ) -> ExecResult:
        argv = _argv(cmd, timeout, max_output_bytes)
        container = await self._running()
        output = _Output(max_output_bytes)
        loop = asyncio.get_running_loop()
        connection = loop.create_future()

        def set_connection(transport: socket.socket) -> None:
            if not connection.done():
                connection.set_result(transport)

        def connected(transport: socket.socket) -> None:
            loop.call_soon_threadsafe(set_connection, transport)

        job = asyncio.create_task(
            asyncio.to_thread(
                self._run,
                container,
                argv,
                workdir,
                env,
                output,
                connected,
                timeout,
            )
        )
        connected_in_time = False
        try:
            # Start the command deadline once Docker attaches the exec socket, while
            # still bounding daemon stalls during exec_create/exec_start.
            async with asyncio.timeout(max(timeout, _CONNECT_TIMEOUT_FLOOR)):
                await asyncio.wait([connection, job], return_when=asyncio.FIRST_COMPLETED)
            connected_in_time = True
            if job.done():
                status = await job
            else:
                status = await asyncio.wait_for(asyncio.shield(job), timeout)
        except (TimeoutError, asyncio.CancelledError) as exc:
            try:
                if not connected_in_time and isinstance(exc, TimeoutError):
                    raise exc
                # Cancellation can arrive even before the SDK starts the exec.
                async with asyncio.timeout(5):
                    await asyncio.wait([connection, job], return_when=asyncio.FIRST_COMPLETED)
                    if connection.done() and not job.done():
                        with suppress(OSError):
                            connection.result().shutdown(socket.SHUT_WR)
                    await asyncio.shield(job)
            except Exception:
                # Never return a usable sandbox with an unaccounted-for runaway process.
                async with self._lifecycle:
                    if self._container is container:
                        await asyncio.to_thread(self._close)
                await asyncio.gather(job, return_exceptions=True)
            if isinstance(exc, asyncio.CancelledError):
                raise
            return output.result(124, True)
        return output.result(status, False)

    @staticmethod
    def _work_io(container: Container, path: str, content: bytes | None) -> bytes:
        argv = [
            "/usr/local/bin/python",
            "-I",
            "-c",
            _WORK_FILES_SCRIPT,
            "read" if content is None else "write",
            path,
            str(len(content or b"")),
        ]
        api = container.client.api
        exec_id = api.exec_create(
            container.id, argv, user="1000:1000", stdin=content is not None, workdir="/"
        )["Id"]
        stdout, stderr = bytearray(), bytearray()
        with closing(api.exec_start(exec_id, socket=True)) as stream:
            prefetched = _drain_buffered_stream(stream)
            if content is not None:
                transport = getattr(stream, "_sock", stream)
                with suppress(BrokenPipeError):
                    transport.sendall(content)
                    transport.shutdown(socket.SHUT_WR)
            for channel, chunk in _iter_exec_frames(stream, prefetched):
                (stderr if channel == STDERR else stdout).extend(chunk)
        status = _exit_code(container, exec_id)
        if status == 3:
            raise FileNotFoundError(path)
        if status != 0:
            raise ValueError(stderr.decode(errors="replace").strip() or "Work file I/O failed")
        return bytes(stdout)

    async def write_work_file(self, rel_path: str, content: str | bytes) -> None:
        _work_files.relative_parts(rel_path)
        data = content.encode() if isinstance(content, str) else content
        await asyncio.to_thread(self._work_io, await self._running(), rel_path, data)

    async def read_work_file(self, rel_path: str) -> bytes:
        _work_files.relative_parts(rel_path)
        return await asyncio.to_thread(self._work_io, await self._running(), rel_path, None)

    def _close(self) -> None:
        if self._container is not None:
            _remove(self._container)
            self._container = None
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    async def close(self) -> None:
        async with self._lifecycle:
            job = asyncio.create_task(asyncio.to_thread(self._close))
            try:
                await asyncio.shield(job)
            finally:
                await job


async def cleanup_orphaned_containers(
    max_age_seconds: float = 86_400,
    *,
    client: docker.DockerClient | None = None,
    active_task_ids: Collection[str] = (),
) -> int:
    """Remove old managed containers, exempting any task IDs still owned by the caller."""
    if not math.isfinite(max_age_seconds) or max_age_seconds < 0:
        raise ValueError("Expected a nonnegative maximum age")

    def cleanup() -> int:
        engine = client or docker.from_env()
        try:
            now = datetime.now(UTC)
            removed = 0
            for container in engine.containers.list(
                all=True, filters={"label": "deepaudit.managed=true"}
            ):
                if container.labels.get("deepaudit.task_id") in active_task_ids:
                    continue
                created = datetime.fromisoformat(container.attrs["Created"])
                if (now - created).total_seconds() >= max_age_seconds:
                    _remove(container)
                    removed += 1
            return removed
        finally:
            if client is None:
                engine.close()

    return await asyncio.to_thread(cleanup)


class LocalProcessSandbox:
    """Explicit test double for trusted local commands. Workdirs map to private copies.

    Commands see native host paths and permissions. Production isolation requires Docker.
    """

    def __init__(self, project_root: Path | None = None):
        self._root = project_root
        self._temp: tempfile.TemporaryDirectory | None = None
        self._processes: set[asyncio.subprocess.Process] = set()
        self._lifecycle = asyncio.Lock()

    async def __aenter__(self) -> Self:
        if self._root is not None:
            await self.start(self._root)
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def start(self, project_root: Path) -> None:
        root = Path(project_root).resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        async with self._lifecycle:
            if self._temp:
                if self._root != root:
                    raise RuntimeError("This task already has a different workspace")
                return
            temp = tempfile.TemporaryDirectory(prefix="deepaudit-test-")
            base = Path(temp.name)

            def prepare() -> None:
                (base / "work").mkdir()
                with project_archive(root, ()) as file, tarfile.open(fileobj=file) as archive:
                    archive.extractall(base / "workspace", filter="tar")

            job = asyncio.create_task(asyncio.to_thread(prepare))
            try:
                await asyncio.shield(job)
            except BaseException:
                try:
                    await job
                finally:
                    temp.cleanup()
                raise
            self._temp, self._root = temp, root

    def _path(self, path: str) -> Path:
        if self._temp is None:
            raise RuntimeError("Sandbox has not been started")
        base = Path(self._temp.name).resolve()
        directory = (base / path.lstrip("/")).resolve()
        if not any(directory.is_relative_to(base / name) for name in ("work", "workspace")):
            raise ValueError("Expected a workdir under /workspace or /work")
        return directory

    @staticmethod
    def _kill(process: asyncio.subprocess.Process) -> None:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    async def exec(
        self,
        cmd: list[str] | str,
        workdir: str = "/workspace",
        timeout: float = 60.0,
        env: dict[str, str] | None = None,
        max_output_bytes: int = 512_000,
    ) -> ExecResult:
        argv = _argv(cmd, timeout, max_output_bytes)
        output = _Output(max_output_bytes)
        async with self._lifecycle:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=self._path(workdir),
                env={**os.environ, **(env or {})},
                start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._processes.add(process)

        async def drain(stream: asyncio.StreamReader, destination: bytearray) -> None:
            while chunk := await stream.read(64 * 1024):
                output.append(destination, chunk)

        done = asyncio.gather(
            process.wait(),
            drain(process.stdout, output.stdout),
            drain(process.stderr, output.stderr),
        )
        try:
            await asyncio.wait_for(asyncio.shield(done), timeout)
        except (TimeoutError, asyncio.CancelledError) as exc:
            self._kill(process)
            await done
            if isinstance(exc, asyncio.CancelledError):
                raise
            return output.result(124, True)
        finally:
            self._processes.discard(process)
        return output.result(process.returncode, False)

    async def write_work_file(self, rel_path: str, content: str | bytes) -> None:
        data = content.encode() if isinstance(content, str) else content
        async with self._lifecycle:
            await asyncio.to_thread(
                _work_files.transfer,
                str(self._path("/work")),
                rel_path,
                io.BytesIO(data),
                write=True,
            )

    async def read_work_file(self, rel_path: str) -> bytes:
        output = io.BytesIO()
        async with self._lifecycle:
            await asyncio.to_thread(
                _work_files.transfer, str(self._path("/work")), rel_path, output, write=False
            )
        return output.getvalue()

    async def close(self) -> None:
        async with self._lifecycle:
            for process in self._processes:
                self._kill(process)
            await asyncio.gather(*(process.wait() for process in self._processes))
            if self._temp:
                await asyncio.to_thread(self._temp.cleanup)
                self._temp = None
