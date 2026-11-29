"""Layer B contracts shared by the sandboxed static taint engines."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Literal
from weakref import WeakValueDictionary

from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from typing_extensions import TypedDict

from ...blackboard.models import SastSignal
from ...sandbox import SandboxProtocol
from ..search import workspace_path

BackendName = Literal["joern", "codeql"]


class FlowStep(TypedDict):
    file_path: str
    line: int
    symbol: str
    code: str


class TaintFlowPath(BaseModel):
    backend: BackendName
    cwe_id: str | None
    rule_id: str
    severity: str
    source_file: str
    source_line: int = Field(gt=0)
    source_symbol: str
    sink_file: str
    sink_line: int = Field(gt=0)
    sink_symbol: str
    steps: list[FlowStep] = Field(min_length=2)
    message: str


def flow_step(file_path: str, line: int, symbol: str, code: str) -> FlowStep:
    path = workspace_path(file_path)
    if path in {".", "<unknown>", "<empty>"} or type(line) is not int or line < 1:
        raise ValueError("Taint step has no workspace source location")
    if not isinstance(symbol, str) or not isinstance(code, str):
        raise ValueError("Expected text for the taint step symbol and code")
    return FlowStep(file_path=path, line=line, symbol=symbol, code=code)


class TaintBackendResult(BaseModel):
    available: bool = False
    backend: str
    built: bool = False
    flows: list[TaintFlowPath] = Field(default_factory=list)
    signals: list[SastSignal] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    duration_ms: int = 0

    def add_path(self, steps: list[FlowStep], signal: SastSignal) -> None:
        first, last = steps[0], steps[-1]
        self.flows.append(
            TaintFlowPath(
                backend=self.backend,
                rule_id=signal.rule_id,
                cwe_id=signal.cwe_id,
                severity=signal.severity,
                message=signal.message,
                steps=steps,
                source_file=first["file_path"],
                source_line=first["line"],
                source_symbol=first["symbol"],
                sink_file=last["file_path"],
                sink_line=last["line"],
                sink_symbol=last["symbol"],
            )
        )
        self.signals.append(signal)


class MethodSpec(BaseModel):
    # The blackboard also accepts older records containing only a "symbol".
    name: str = Field(
        min_length=1, validation_alias=AliasChoices("name", "symbol", "method_pattern")
    )
    method_pattern: str = Field(
        min_length=1, validation_alias=AliasChoices("method_pattern", "symbol", "name")
    )
    class_pattern: str | None = None
    language: str | None = None


class SourceSpec(MethodSpec):
    """Zero-based explicit parameter. None or -1 denotes the returned value."""

    param_index: int | None = Field(default=None, ge=-1, le=2**31 - 2)
    kind: str = "remote"


class SinkSpec(MethodSpec):
    """Zero-based explicit argument, excluding the receiver."""

    arg_index: int = Field(default=0, ge=0, le=2**31 - 2)
    cwe_id: str | None = None


class ProjectTaintSpec(BaseModel):
    """Typed view of a blackboard CustomTaintSpec or its serialized checkpoint."""

    model_config = ConfigDict(from_attributes=True)

    sources: list[SourceSpec] = Field(default_factory=list)
    sinks: list[SinkSpec] = Field(default_factory=list)
    sanitizers: list[MethodSpec] = Field(default_factory=list)
    notes: str = ""


def language_name(name: str) -> str:
    name = name.strip().lower()
    return {
        "c++": "cpp",
        "c/c++": "c-cpp",
        "c#": "csharp",
        "golang": "go",
        "js": "javascript",
        "ts": "typescript",
        "py": "python",
        "js/ts": "javascript-typescript",
        "java/kotlin": "java-kotlin",
    }.get(name, name)


# Separate factory instances for the same task share the fixed script/report paths.
_LOCKS: WeakValueDictionary[tuple[int, str], asyncio.Lock] = WeakValueDictionary()


class TaintBackend(ABC):
    name: BackendName
    license_notice: str
    binaries: tuple[str, ...]

    async def is_available(self, sandbox: SandboxProtocol) -> bool:
        probe = " && ".join(f"command -v {binary}" for binary in self.binaries)
        try:
            result = await sandbox.exec(["sh", "-c", probe], workdir="/work", timeout=5)
        except FileNotFoundError:
            return False
        return result.exit_code == 0 and not result.timed_out

    async def _run(
        self,
        sandbox: SandboxProtocol,
        timeout: float,
        operation: Callable[[TaintBackendResult], Awaitable[None]],
    ) -> TaintBackendResult:
        started = time.monotonic()
        result = TaintBackendResult(backend=self.name)
        try:
            async with asyncio.timeout(timeout):
                async with _LOCKS.setdefault((id(sandbox), self.name), asyncio.Lock()):
                    result.available = await self.is_available(sandbox)
                    if result.available:
                        await operation(result)
                    else:
                        result.warnings.append(
                            f"Unavailable in this sandbox: {' and '.join(self.binaries)} required."
                        )
        except TimeoutError:
            result.errors.append(f"{self.name} timed out after {timeout:g}s")
        except Exception as exc:
            # An optional engine may fail without interrupting the Layer A audit.
            result.errors.append(f"{self.name}: {exc}")
        result.duration_ms = round((time.monotonic() - started) * 1000)
        result.signals = list({s.signal_id: s for s in result.signals}.values())
        return result

    @abstractmethod
    async def build(
        self,
        sandbox: SandboxProtocol,
        languages: list[str],
        timeout: float = 300.0,
    ) -> TaintBackendResult: ...

    @abstractmethod
    async def run_taint_analysis(
        self,
        sandbox: SandboxProtocol,
        spec: ProjectTaintSpec | None = None,
        timeout: float = 180.0,
    ) -> TaintBackendResult: ...

    @abstractmethod
    async def query_flows(
        self,
        sandbox: SandboxProtocol,
        source_pattern: str,
        sink_pattern: str,
        sanitizer_pattern: str | None = None,
        max_flows: int = 20,
        timeout: float = 90.0,
    ) -> list[TaintFlowPath]: ...


def create_taint_backend(engine_mode: str) -> TaintBackend | None:
    if engine_mode == "deep_joern":
        from .joern import JoernBackend

        return JoernBackend()
    if engine_mode == "deep_codeql":
        from .codeql import CodeQLBackend

        return CodeQLBackend()
    return None
