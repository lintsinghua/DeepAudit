"""Task-scoped LSP clients for the immutable sandbox workspace."""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from functools import partial
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4

from ..sandbox import PersistentSandbox, SandboxProtocol
from .indexer import MAX_FILE_BYTES
from .languages import LANGUAGE_BY_SUFFIX
from .search import checked_search_path, workspace_files, workspace_path

COMMANDS = {
    "python": ("basedpyright-langserver", "--stdio"),
    "javascript": ("typescript-language-server", "--stdio"),
    "typescript": ("typescript-language-server", "--stdio"),
    "go": ("gopls", "serve"),
    "java": ("jdtls",),
    "c": ("clangd",),
    "cpp": ("clangd",),
    "rust": ("rust-analyzer",),
}
TransportFactory = Callable[[list[str]], Awaitable[asyncio.subprocess.Process]]
ROOT_URI = "file:///workspace"
FOLDERS = [{"uri": ROOT_URI, "name": "workspace"}]
_TRANSPORT_ERRORS = (OSError, EOFError, ValueError, RuntimeError, asyncio.LimitOverrunError)

# Killing a docker exec client does not kill its remote process. Language servers
# may also spawn workers. A per-session environment tag identifies just these
# processes; pidfds keep a recycled PID from receiving the signal.
_STOP_REMOTE = """
import os, signal, sys
from pathlib import Path
tag = sys.argv[1].encode()
for proc in Path('/proc').iterdir():
    if proc.name.isdecimal():
        try:
            fd = os.pidfd_open(int(proc.name))
            try:
                if tag in (proc / 'environ').read_bytes().split(b'\\x00'):
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)
        except (ProcessLookupError, FileNotFoundError, PermissionError):
            pass
"""


def encode_frame(message: dict) -> bytes:
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body


async def read_frame(reader: asyncio.StreamReader) -> dict:
    headers = await reader.readuntil(b"\r\n\r\n")
    lengths = []
    for header in headers.split(b"\r\n"):
        key, _, value = header.partition(b":")
        if key.lower() == b"content-length":
            lengths.append(value.strip())
    if len(lengths) != 1 or not lengths[0].isdigit() or int(lengths[0]) > 16 * 1024 * 1024:
        raise ValueError("Invalid LSP Content-Length")
    message = json.loads(await reader.readexactly(int(lengths[0])))
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise ValueError("Invalid JSON-RPC message")
    return message


def uri_path(uri: str) -> str | None:
    parsed = urlsplit(uri)
    if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
        return None
    try:
        path = PurePosixPath(unquote(parsed.path)).relative_to("/workspace")
        return workspace_path(str(path))
    except ValueError:
        return None


class _ResponseError(Exception):
    """A valid error response to a single method on a live server."""


class _Session:
    def __init__(self, command: tuple[str, ...], timeout: float):
        self.command = command
        self.timeout = timeout
        self.lock = asyncio.Lock()
        self.process: asyncio.subprocess.Process | None = None
        self.failed = False
        self.sequence = 0
        self.tag = f"DEEPAUDIT_LSP_SESSION={uuid4().hex}"
        # Only non-BMP offsets are needed to translate subsequent Unicode columns to UTF-16.
        self.opened: dict[str, dict[int, list[int]]] = {}

    async def send(self, message: dict) -> None:
        writer = self.process.stdin
        writer.write(encode_frame({"jsonrpc": "2.0", **message}))
        await writer.drain()

    async def request(self, method: str, params: dict | None = None):
        async with asyncio.timeout(self.timeout):
            self.sequence += 1
            request_id = self.sequence
            await self.send({"id": request_id, "method": method, "params": params})
            while True:
                message = await read_frame(self.process.stdout)
                if "method" in message:
                    if "id" in message:
                        await self.reply(message)
                elif message.get("id") == request_id:
                    if "error" in message:
                        raise _ResponseError(str(message["error"]))
                    return message["result"]

    async def reply(self, message: dict) -> None:
        method = message["method"]
        if method == "workspace/configuration":
            response = {"result": [None] * len(message["params"]["items"])}
        elif method == "workspace/workspaceFolders":
            response = {"result": FOLDERS}
        elif method in {
            "client/registerCapability",
            "client/unregisterCapability",
            "window/workDoneProgress/create",
        }:
            response = {"result": None}
        else:
            response = {"error": {"code": -32601, "message": f"Unsupported method {method}"}}
        await self.send({"id": message["id"], **response})

    async def start(self, factory: TransportFactory) -> None:
        async with asyncio.timeout(self.timeout):
            self.process = await factory(list(self.command))
            await self.request(
                "initialize",
                {
                    "processId": None,
                    "rootUri": ROOT_URI,
                    "workspaceFolders": FOLDERS,
                    "capabilities": {
                        "general": {"positionEncodings": ["utf-16"]},
                        "workspace": {"configuration": True, "workspaceFolders": True},
                        "textDocument": {"definition": {"linkSupport": True}, "callHierarchy": {}},
                    },
                },
            )
            await self.send({"method": "initialized", "params": {}})

    async def open(self, sandbox: SandboxProtocol, path: str, uri: str, lang: str) -> bool:
        if uri in self.opened:
            return True
        async with asyncio.timeout(self.timeout):
            try:
                path = await checked_search_path(sandbox, path)
            except (FileNotFoundError, ValueError):
                return False
            document = await sandbox.exec(
                ["cat", "--", path], max_output_bytes=MAX_FILE_BYTES, timeout=self.timeout
            )
            if document.exit_code or document.truncated:
                return False
            await self.send(
                {
                    "method": "textDocument/didOpen",
                    "params": {
                        "textDocument": {
                            "uri": uri,
                            "languageId": lang,
                            "version": 1,
                            "text": document.stdout,
                        }
                    },
                }
            )
            offsets = {}
            for row, line in enumerate(document.stdout.split("\n")):
                if positions := [m.start() for m in re.finditer(r"[\U00010000-\U0010ffff]", line)]:
                    offsets[row] = positions
            self.opened[uri] = offsets
            return True


async def _drain_and_wait(process: asyncio.subprocess.Process) -> None:
    # A full unread stdout pipe can otherwise block Process.wait() even after SIGKILL.
    while await process.stdout.read(65536):
        pass
    await process.wait()


def _hierarchy_node(item: dict) -> dict | None:
    path = uri_path(item["uri"])
    if path is None:
        return None
    start = item["selectionRange"]["start"]
    return {
        "name": item["name"],
        "file_path": path,
        "line_start": start["line"] + 1,
        "incoming": [],
        "outgoing": [],
    }


async def _hierarchy(session: _Session, params: dict, direction: str, depth: int, max_nodes: int):
    items = await session.request("textDocument/prepareCallHierarchy", params)
    if not items or max_nodes < 1:
        return None
    item = items[0]
    root = _hierarchy_node(item)
    if root is None:
        return None
    sides = ("incoming", "outgoing") if direction == "both" else (direction,)
    queue = deque((item, root, side, 0) for side in sides)
    seen = {(side, item["uri"], root["line_start"], root["name"]) for side in sides}
    count = 1
    while queue and count < max_nodes:
        current, node, side, level = queue.popleft()
        if level >= depth:
            continue
        calls = await session.request(f"callHierarchy/{side}Calls", {"item": current})
        for call in calls or ():
            target = call["from" if side == "incoming" else "to"]
            child = _hierarchy_node(target)
            if child is None:
                continue
            key = (side, target["uri"], child["line_start"], child["name"])
            if key in seen:
                continue
            seen.add(key)
            node[side].append(child)
            queue.append((target, child, side, level + 1))
            count += 1
            if count == max_nodes:
                break
    return root


class LSPBridge:
    """Public positions are one-based Unicode columns. Location responses use LSP wire ranges."""

    def __init__(
        self,
        sandbox: SandboxProtocol,
        *,
        primary_languages: Iterable[str] | None = None,
        timeout: float = 8,
        transport_factory: TransportFactory | None = None,
    ):
        if timeout <= 0:
            raise ValueError("Expected a positive LSP timeout")
        self.sandbox = sandbox
        self.timeout = timeout
        self._factory = transport_factory
        self._primary = self._select(primary_languages) if primary_languages is not None else None
        self._selection_lock = asyncio.Lock()
        self._sessions: dict[tuple[str, ...], _Session] = {}
        self._closed = False

    @staticmethod
    def _select(ranked: Iterable[str]) -> set[str]:
        primary = set()
        for language in ranked:
            lang = "typescript" if language == "tsx" else language
            if lang in COMMANDS:
                primary.add(lang)
            if len(primary) == 2:
                break
        return primary

    async def _primary_languages(self) -> set[str]:
        async with self._selection_lock:
            if self._primary is None:
                paths = await workspace_files(self.sandbox, timeout=self.timeout)
                counts = Counter(
                    LANGUAGE_BY_SUFFIX.get(PurePosixPath(path).suffix.lower()) for path in paths
                )
                counts.pop(None, None)
                self._primary = self._select(sorted(counts, key=lambda lang: (-counts[lang], lang)))
            return self._primary

    async def _docker_transport(
        self, command: list[str], *, tag: str
    ) -> asyncio.subprocess.Process:
        if not isinstance(self.sandbox, PersistentSandbox):
            raise RuntimeError("An interactive transport is required for this sandbox")
        container = await self.sandbox._running()
        return await asyncio.create_subprocess_exec(
            "docker",
            "exec",
            "-i",
            container.id,
            "env",
            tag,
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

    async def _stop(self, session: _Session) -> None:
        process = session.process
        if process is None:
            return
        clean_exit = False
        try:
            if not session.failed and process.returncode is None:
                async with asyncio.timeout(self.timeout):
                    await session.request("shutdown")
                    await session.send({"method": "exit"})
                process.stdin.close()
                await asyncio.wait_for(_drain_and_wait(process), min(self.timeout, 1))
                clean_exit = process.returncode == 0
        except (*_TRANSPORT_ERRORS, _ResponseError, KeyError):
            pass
        finally:
            process.stdin.close()
            if not clean_exit:
                try:
                    if self._factory is None:
                        with suppress(RuntimeError, OSError):
                            await self.sandbox.exec(
                                ["/usr/local/bin/python", "-I", "-c", _STOP_REMOTE, session.tag],
                                timeout=2,
                            )
                finally:
                    if process.returncode is None:
                        with suppress(ProcessLookupError):
                            process.kill()
                    await _drain_and_wait(process)
            session.process = None
            session.opened.clear()

    async def _navigate(self, method: str, file_path: str, line: int, column: int, **options):
        path = workspace_path(file_path)
        if line < 1 or column < 1:
            raise ValueError("LSP lines and columns start at one")
        suffix = PurePosixPath(path).suffix.lower()
        lang = LANGUAGE_BY_SUFFIX.get(suffix)
        command = COMMANDS.get(lang)
        if self._closed or not command:
            return None
        try:
            primary = await self._primary_languages()
            if self._closed or lang not in primary:
                return None
        except _TRANSPORT_ERRORS:
            return None
        session = self._sessions.get(command)
        if session is None:
            session = self._sessions[command] = _Session(command, self.timeout)
        try:
            await asyncio.wait_for(session.lock.acquire(), self.timeout)
        except TimeoutError:
            return None
        try:
            if session.failed or self._closed:
                return None
            if session.process is None:
                try:
                    factory = self._factory or partial(self._docker_transport, tag=session.tag)
                    await session.start(factory)
                except _ResponseError as exc:
                    raise RuntimeError("LSP initialization failed") from exc
            uri = f"{ROOT_URI}/{quote(path)}"
            language_id = {".tsx": "typescriptreact", ".jsx": "javascriptreact"}.get(suffix, lang)
            if not await session.open(self.sandbox, path, uri, language_id):
                return None
            row, col = line - 1, column - 1
            col += sum(offset < col for offset in session.opened[uri].get(row, ()))
            params = {"textDocument": {"uri": uri}, "position": {"line": row, "character": col}}
            if method == "call_hierarchy":
                return await _hierarchy(session, params, **options)
            return await session.request(method, {**params, **options})
        except _ResponseError:
            return None
        except (*_TRANSPORT_ERRORS, KeyError, TypeError):
            session.failed = True
            await self._stop(session)
            return None
        except asyncio.CancelledError:
            session.failed = True
            await self._stop(session)
            raise
        finally:
            session.lock.release()

    async def goto_definition(self, file_path: str, line: int, column: int):
        return await self._navigate("textDocument/definition", file_path, line, column)

    async def find_references(self, file_path: str, line: int, column: int):
        return await self._navigate(
            "textDocument/references",
            file_path,
            line,
            column,
            context={"includeDeclaration": False},
        )

    async def find_implementations(self, file_path: str, line: int, column: int):
        return await self._navigate("textDocument/implementation", file_path, line, column)

    async def call_hierarchy(
        self,
        file_path: str,
        line: int,
        column: int,
        *,
        direction: str = "both",
        depth: int = 1,
        max_nodes: int = 80,
    ):
        if direction not in {"incoming", "outgoing", "both"}:
            raise ValueError("direction must be incoming, outgoing or both")
        return await self._navigate(
            "call_hierarchy",
            file_path,
            line,
            column,
            direction=direction,
            depth=depth,
            max_nodes=max_nodes,
        )

    async def close(self) -> None:
        self._closed = True
        for session in self._sessions.values():
            async with session.lock:
                await self._stop(session)
