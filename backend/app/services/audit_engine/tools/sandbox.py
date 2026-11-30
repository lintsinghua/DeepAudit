"""Sandboxed Tier A/B verification tools (strictly confined to /work and container loopback)."""

import json
import posixpath
from typing import Literal

from pydantic import Field, model_validator

from ..runtime.tool_protocol import ToolExecutionResult
from ._base import AuditTool, NonEmpty, ToolArgs

_SCRIPT_RUNNERS: dict[str, list[str]] = {
    "python": ["python3"],
    "node": ["node"],
    "php": ["php"],
    "sh": ["sh"],
}

_DEFAULT_EXTENSIONS: dict[str, str] = {
    "python": ".py",
    "node": ".js",
    "php": ".php",
    "sh": ".sh",
}

_HTTP_PROBE_SCRIPT = """\
import json, sys, urllib.error, urllib.request

cfg = json.loads(sys.argv[1])
url = f"http://127.0.0.1:{cfg['port']}{cfg['path']}"
data = cfg["body"].encode("utf-8") if cfg.get("body") is not None else None
req = urllib.request.Request(url, data=data, headers=cfg.get("headers") or {}, method=cfg["method"])
try:
    with urllib.request.urlopen(req, timeout=cfg["timeout"]) as resp:
        body = resp.read(65536).decode("utf-8", errors="replace")
        print(json.dumps({
            "status": resp.status,
            "headers": dict(resp.headers.items()),
            "body": body,
        }, ensure_ascii=False))
except urllib.error.HTTPError as exc:
    body = exc.read(65536).decode("utf-8", errors="replace")
    print(json.dumps({
        "status": exc.code,
        "headers": dict(exc.headers.items()) if exc.headers else {},
        "body": body,
    }, ensure_ascii=False))
except Exception as exc:
    print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
    sys.exit(2)
"""


def _safe_work_relpath(name: str) -> str:
    cleaned = name.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or "\x00" in cleaned:
        raise ValueError("script_name must be a relative path inside /work")
    norm = posixpath.normpath(cleaned)
    if norm in {".", ".."} or norm.startswith("../"):
        raise ValueError("script_name must stay inside /work")
    return norm


def _safe_workdir(workdir: str) -> str:
    norm = posixpath.normpath(workdir.strip().replace("\\", "/"))
    if norm not in {"/work", "/workspace"} and not norm.startswith(("/work/", "/workspace/")):
        raise ValueError("workdir must be inside /work or /workspace")
    return norm


class SandboxExecArgs(ToolArgs):
    command: list[NonEmpty] | None = Field(
        None,
        description="Argv list to run inside the isolated sandbox (e.g. ['pytest', '-q']).",
    )
    script_language: Literal["python", "node", "php", "sh"] | None = Field(
        None,
        description="Write script_content into /work/<script_name> and run it with this interpreter.",
    )
    script_content: str | None = Field(
        None,
        description="Verification script body that imports real modules from /workspace (Tier B/A).",
    )
    script_name: str = Field(
        "verify_script",
        description="Relative filename inside /work when writing script_content.",
    )
    workdir: str = Field("/work", description="Working directory inside sandbox (/work or /workspace).")
    timeout: float = Field(30.0, ge=1.0, le=120.0)

    @model_validator(mode="after")
    def _validate_mode(self) -> "SandboxExecArgs":
        has_cmd = bool(self.command)
        has_script = self.script_content is not None or self.script_language is not None
        if has_cmd and has_script:
            raise ValueError("Provide either command or script_language+script_content, not both")
        if not has_cmd and not has_script:
            raise ValueError("Provide either command or script_language+script_content")
        if has_script and (not self.script_language or not self.script_content):
            raise ValueError("Both script_language and script_content are required for script mode")
        return self


class SandboxExecTool(AuditTool[SandboxExecArgs]):
    name = "sandbox_exec"
    description = (
        "Run a Tier A/B verification command or faithful module-importing script inside the "
        "network-isolated task sandbox (/workspace is read-only source, /work is writable scratch)."
    )
    args_model = SandboxExecArgs
    read_only = False
    timeout_seconds = 130.0

    async def execute(self, args: SandboxExecArgs) -> ToolExecutionResult:
        sandbox = self.ctx.sandbox
        if sandbox is None:
            return ToolExecutionResult.failure("unavailable", "No sandbox is configured for this task.")
        try:
            workdir = _safe_workdir(args.workdir)
        except ValueError as exc:
            return ToolExecutionResult.failure("invalid_workdir", str(exc))

        env = {
            "PYTHONPATH": "/workspace",
            "NODE_PATH": "/workspace/node_modules:/workspace",
        }
        if args.script_language and args.script_content is not None:
            try:
                rel = _safe_work_relpath(args.script_name)
            except ValueError as exc:
                return ToolExecutionResult.failure("invalid_script_name", str(exc))
            ext = _DEFAULT_EXTENSIONS[args.script_language]
            if not rel.endswith(ext):
                rel = f"{rel}{ext}"
            await sandbox.write_work_file(rel, args.script_content)
            cmd = [*_SCRIPT_RUNNERS[args.script_language], f"/work/{rel}"]
        else:
            cmd = list(args.command or [])

        res = await sandbox.exec(cmd, workdir=workdir, timeout=args.timeout, env=env)
        return await self.output(
            {
                "exit_code": res.exit_code,
                "stdout": res.stdout,
                "stderr": res.stderr,
                "duration_ms": res.duration_ms,
                "timed_out": res.timed_out,
                "truncated": res.truncated,
            }
        )


class SandboxHttpArgs(ToolArgs):
    method: Literal["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"] = "GET"
    path: NonEmpty = Field(description="Request path starting with '/', e.g. '/api/orders/ord-200'.")
    port: int = Field(ge=1, le=65535, description="Loopback port inside the isolated sandbox.")
    headers: dict[str, str] | None = None
    body: str | None = None
    timeout: float = Field(10.0, ge=1.0, le=60.0)

    @model_validator(mode="after")
    def _validate_loopback_path(self) -> "SandboxHttpArgs":
        if not self.path.startswith("/") or self.path.startswith("//"):
            raise ValueError("path must be a relative HTTP path starting with a single '/'")
        if any(ch in self.path for ch in ("\r", "\n", " ", "\t")):
            raise ValueError("path must not contain whitespace or control characters")
        if "://" in self.path:
            raise ValueError("Only loopback paths on 127.0.0.1 are permitted; do not pass full URLs")
        return self


class SandboxHttpTool(AuditTool[SandboxHttpArgs]):
    name = "sandbox_http"
    description = (
        "Send a loopback-only HTTP request to http://127.0.0.1:<port><path> inside the "
        "network-isolated task sandbox to verify a locally started target service (Tier A)."
    )
    args_model = SandboxHttpArgs
    read_only = False
    timeout_seconds = 65.0

    async def execute(self, args: SandboxHttpArgs) -> ToolExecutionResult:
        sandbox = self.ctx.sandbox
        if sandbox is None:
            return ToolExecutionResult.failure("unavailable", "No sandbox is configured for this task.")
        payload = json.dumps(
            {
                "method": args.method,
                "path": args.path,
                "port": args.port,
                "headers": args.headers or {},
                "body": args.body,
                "timeout": args.timeout,
            },
            ensure_ascii=False,
        )
        res = await sandbox.exec(
            ["python3", "-c", _HTTP_PROBE_SCRIPT, payload],
            workdir="/work",
            timeout=args.timeout + 5.0,
        )
        parsed = None
        if res.stdout.strip():
            try:
                parsed = json.loads(res.stdout.strip().splitlines()[-1])
            except json.JSONDecodeError:
                parsed = None
        if res.timed_out or res.exit_code != 0 or (isinstance(parsed, dict) and "error" in parsed):
            err = parsed.get("error") if isinstance(parsed, dict) else (res.stderr or "HTTP request failed")
            return ToolExecutionResult.failure(
                "http_error",
                str(err),
                exit_code=res.exit_code,
                timed_out=res.timed_out,
            )
        return await self.output(parsed if parsed is not None else {"raw": res.stdout})
