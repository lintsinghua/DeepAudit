"""Build native tool declarations for one agent and one audit task."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..blackboard import AuditBlackboard, HardGateValidator
from ..intelligence import CodeIntelligenceService
from ..intelligence.search import workspace_path
from ..runtime.events import TaskEventBus
from ..runtime.tool_protocol import BaseAuditTool
from ..sandbox import SandboxProtocol
from ..sast import CustomRuleRunner
from .blackboard import BlackboardOpsTool, QuerySignalsTool, ReadArtifactTool
from .rules import RunCustomRuleTool, TaintQueryTool
from .sandbox import SandboxExecTool, SandboxHttpTool
from .source import AstSearchTool, CodeSearchTool, ReadCodeTool, RepoMapTool, SymbolNavTool
from .submissions import SubmitArtifactTool


@dataclass
class AuditToolContext:
    task_id: str
    agent_id: str
    role: str
    project_root: Path
    intelligence: CodeIntelligenceService
    blackboard: AuditBlackboard
    hard_gate: HardGateValidator
    sandbox: SandboxProtocol | None = None
    custom_rule_runner: CustomRuleRunner | None = None
    taint_backend: Any | None = None
    event_bus: TaskEventBus | None = None
    # For backends with async availability probes, pass build.available and build.built.
    # Registry construction is synchronous and must never start a sandbox probe.
    taint_backend_ready: bool | None = None
    in_scope_files: set[str] | None = None

    tool_timeout_seconds: float | None = None

    def includes_file(self, file_path: str) -> bool:
        if self.in_scope_files is None:
            return True
        try:
            return workspace_path(file_path) in self.in_scope_files
        except ValueError:
            return False

    def has_taint_index(self) -> bool:
        backend = self.taint_backend
        if self.sandbox is None or not callable(getattr(backend, "query_flows", None)):
            return False
        if self.taint_backend_ready is False or getattr(backend, "available", True) is False:
            return False
        if getattr(backend, "built", True) is False:
            return False
        if self.taint_backend_ready is not None:
            return self.taint_backend_ready
        # A query-only adapter can represent an already-open index. A backend
        # that advertises a separate availability check needs a known result.
        return getattr(backend, "available", getattr(backend, "is_available", True)) is True


_SOURCE = (RepoMapTool, CodeSearchTool, ReadCodeTool, SymbolNavTool)
_REVIEW = (*_SOURCE, AstSearchTool, QuerySignalsTool, BlackboardOpsTool)
_BY_ROLE = {
    "architect": _REVIEW,
    "hunter": (*_REVIEW, RunCustomRuleTool),
    "critic": _REVIEW,
    "verifier": (*_SOURCE, SandboxExecTool, SandboxHttpTool),
}


def build_tools_for_role(role: str, ctx: AuditToolContext) -> dict[str, BaseAuditTool]:
    if role not in _BY_ROLE:
        raise ValueError(f"Unknown audit role: {role}")
    if role != ctx.role:
        raise ValueError("Requested role must match the agent's tool context")
    classes = (*_BY_ROLE[role], SubmitArtifactTool, ReadArtifactTool)
    if role in {"hunter", "critic"} and ctx.has_taint_index():
        classes += (TaintQueryTool,)
    return {cls.name: cls(ctx) for cls in classes}
