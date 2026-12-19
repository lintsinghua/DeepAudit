"""Six-phase, task-local coordination of the v2 source audit."""

import asyncio
import json
import posixpath
import re
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterable
from contextlib import AsyncExitStack
from copy import deepcopy
from dataclasses import asdict
from itertools import chain, islice
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal

from app.services.llm import LLMService
from app.services.llm.types import FatalLLMError
from app.utils.async_utils import prepare_in_thread
from docker.errors import DockerException

from ..blackboard import AuditBlackboard, AuditSlice, CustomTaintSpec, HardGateValidator, SastSignal
from ..blackboard.artifacts import MAX_INLINE_CHARS, MAX_INLINE_LINES
from ..blackboard.store import blackboard_delta
from ..intelligence import CodeIndex, CodeIntelligenceService, LSPBridge
from ..intelligence._detection import TEST_PATH
from ..intelligence.backends import ProjectTaintSpec, TaintBackendResult, create_taint_backend
from ..pipeline import (
    AgentTreeNodeRecord,
    AuditCoverage,
    AuditPipelineConfig,
    AuditPipelineResult,
    CheckpointSaver,
    Phase,
    StateSync,
    _compact_agent_checkpoint,
)
from ..runtime import (
    AgentConfig,
    AgentRunner,
    ContextManager,
    ModelRole,
    RuntimeEvent,
    TaskEventBus,
)
from ..runtime.gateway import is_recoverable_error
from ..runtime.loop import blackboard_arguments
from ..sandbox import PersistentSandbox, SandboxImageRouter, SandboxSpec
from ..sast import BaselineSastRunner, CustomRuleRunner
from ..tools import AuditToolContext
from .assignments import _AssignedSubmission, assignment_tools
from .budget import AuditGateway, AuditTokenBudget
from .prompts import (
    ARCHITECT_SYSTEM_PROMPT,
    CRITIC_SYSTEM_PROMPT,
    HUNTER_SYSTEM_PROMPTS,
    VERIFIER_SYSTEM_PROMPT,
)
from .slicer import MAX_VARIANT_SLICES, RiskWeightedSlicer

_FAILED_ATTEMPTS = {"failed", "max_iterations", "budget_exhausted", "cancelled"}
_FULL_SLICE_INTERVAL = 16
_TEST_FILENAME = re.compile(
    r"^(?:tests?|specs?)(?:[._-]|$)|[._-](?:tests?|specs?)$|(?:Tests?|Specs?)$"
)


class TaskCompleteEvent(RuntimeEvent):
    event_type: Literal["task_complete"] = "task_complete"


def _build_index(root, database, *, exclude_patterns, target_files, cancel_check):
    # Build and close on the writer thread. The event loop opens its own SQLite connection.
    with CodeIndex(root, database) as writer:
        writer._db.set_progress_handler(cancel_check, 1000)
        return writer.build(exclude_patterns=exclude_patterns, target_files=target_files)


def _candidate_test_files(file_path: str | None, tests: list[PurePosixPath]) -> list[str]:
    """Prefer a test of the same file, then its module, breaking ties by directory distance."""
    if not file_path:
        return []
    source = PurePosixPath(file_path)
    stem, module = source.stem.casefold(), source.parent.name.casefold()
    matches = []
    for test in tests:
        path = test.as_posix()
        if (
            test.suffix not in {".py", ".js", ".cjs", ".mjs"}
            or not TEST_PATH.search(path)
            or "/components/debug/" in f"/{path.casefold()}"
        ):
            continue
        folders = {part.casefold() for part in test.parent.parts}
        if folders.isdisjoint(
            {"test", "tests", "spec", "specs", "__tests__"}
        ) and not _TEST_FILENAME.search(test.stem):
            continue
        name = re.sub(
            r"^(?:tests?|specs?)[_.-]|[_.-]?(?:tests?|specs?)$", "", test.stem, flags=re.I
        ).casefold()
        if name in (stem, f"test{stem}", f"spec{stem}"):
            rank = 0
        elif stem in folders or re.search(rf"(?:^|[_.-]){re.escape(stem)}(?:[_.-]|$)", name):
            rank = 1
        elif module and (module in folders or name == module):
            rank = 2
        else:
            continue
        common = PurePosixPath(posixpath.commonpath((source.parent, test.parent)))
        distance = len(source.parent.parts) + len(test.parent.parts) - 2 * len(common.parts)
        matches.append((rank, distance, path))
    return [path for _, _, path in sorted(matches)[:5]]


class AuditOrchestrator:
    def __init__(
        self,
        config: AuditPipelineConfig,
        llm_service: LLMService,
        *,
        event_bus: TaskEventBus | None = None,
        cancel_event: asyncio.Event | None = None,
        on_state_sync: StateSync | None = None,
        on_checkpoint: CheckpointSaver | None = None,
    ):
        self.config = config
        self.root = config.project_root.resolve(strict=True)
        self.bus = event_bus if event_bus is not None else TaskEventBus(config.task_id)
        if self.bus.task_id != config.task_id:
            raise ValueError("Event bus and pipeline must belong to the same task")
        self.cancel = cancel_event if cancel_event is not None else asyncio.Event()
        self.on_state_sync = on_state_sync
        self.on_checkpoint = on_checkpoint
        self.checkpoint_lock = asyncio.Lock()
        self._last_checkpoint_board: dict | None = None
        self._checkpoint_warning_count = 0
        self.agent_checkpoints: dict[str, dict] = {}
        self.slice_checkpoints: dict[str, dict] = {}
        self.finding_checkpoints: dict[tuple[str, str], dict] = {}
        self.baseline_completed = False
        self.architect_completed = False
        self.budget = AuditTokenBudget(config.token_budget or None)
        self.gateway = AuditGateway(llm_service, self.budget)
        self.slots = asyncio.Semaphore(config.max_concurrency)
        self.slicer = RiskWeightedSlicer(config.audit_profile)
        self.hard_gate = HardGateValidator(self.root)
        self.root_node = AgentTreeNodeRecord(
            agent_id="orchestrator", role="orchestrator", name="Audit orchestrator"
        )
        self.nodes = {self.root_node.agent_id: self.root_node}
        self.phase: Phase = "baseline"
        self.status = "running"
        self.error: str | None = None
        self.warnings: list[str] = []
        self.repo_stats = {}
        self.in_scope_files: set[str] | None = None
        self.sandbox = None
        self.custom_rules = None
        self.taint_backend = None
        self.taint_ready = False
        self.p0_signals: set[str] = set()
        self.budget_limited = False
        self.partial = False
        self.started = False
        self._run_started: float | None = None
        self._prior_duration_ms = 0

    async def _event(self, kind, message, **payload):
        await self.bus.publish(
            RuntimeEvent(
                task_id=self.config.task_id,
                agent_id=self.root_node.agent_id,
                agent_role="orchestrator",
                phase=self.phase,
                event_type=kind,
                message=message,
                payload=payload,
            )
        )

    async def _warn(self, text):
        self.warnings.append(text)
        await self._event("warning", text)

    def _mark_superseded(self, slices: list[dict]) -> None:
        if not any(node.status in _FAILED_ATTEMPTS for node in self.nodes.values()):
            return
        completed_slices = {
            s["slice_id"]: s["assigned_agent_id"] for s in slices if s["status"] == "completed"
        }
        reviewed = {"critic": set(), "verifier": set()}
        # A later failed re-verification of an inconclusive result is still outstanding.
        for node in reversed(self.nodes.values()):
            if node.role in reviewed and node.status == "completed":
                reviewed[node.role].update(node.checkpoint_state.get("finding_ids", ()))
            if node.status not in _FAILED_ATTEMPTS:
                continue
            if node.role == "hunter":
                covered = (
                    node.slice_id in completed_slices
                    and completed_slices[node.slice_id] != node.agent_id
                )
            else:
                ids = node.checkpoint_state.get("finding_ids", ())
                covered = node.role in reviewed and ids and reviewed[node.role].issuperset(ids)
            if covered:
                node.status = "superseded"
                node.checkpoint_state = _compact_agent_checkpoint(
                    node.checkpoint_state, node.status
                )

    async def _snapshot(self, board: dict | None = None) -> AuditPipelineResult:
        board = board.copy() if board is not None else await self.board.to_snapshot()
        slices = list(board.pop("slices").values())
        self._mark_superseded(slices)
        if self._run_started is not None:
            self.root_node.duration_ms = self._prior_duration_ms + round(
                (monotonic() - self._run_started) * 1000
            )
        signals = list(board.pop("signals").values())
        findings = list(board.pop("findings").values())
        coverage = AuditCoverage(
            slices_total=len(slices),
            slices_completed=sum(s["status"] == "completed" for s in slices),
            slices_skipped_budget=sum(s["status"] == "skipped_budget" for s in slices),
            signals_total=len(signals),
            signals_triaged=sum(s["triage_status"] != "pending" for s in signals),
            findings_confirmed=sum(f["verification_status"] == "confirmed" for f in findings),
            findings_rejected_fp=sum(f["critic_verdict"] == "rejected_fp" for f in findings),
        )
        accepted = [f for f in findings if f["critic_verdict"] in {"accepted", "downgraded"}]
        deductions = {"critical": 25, "high": 15, "medium": 8, "low": 3, "info": 1}
        score = None
        if self.status == "completed" and coverage.slices_completed:
            score = max(0, 100 - sum(deductions.get(f["severity"].lower(), 3) for f in accepted))
        self.root_node.findings_count = len(accepted)
        self.root_node.checkpoint_state = {"phase": self.phase, "status": self.status}
        if self.status != "running":
            self.root_node.result_summary = self.error or (
                f"{coverage.slices_completed}/{coverage.slices_total} slices completed, "
                f"{len(accepted)} findings accepted, {coverage.findings_rejected_fp} rejected."
            )
        usage = self.budget.usage.model_dump()
        if not self.budget.cost_known and not self.budget.has_observed_cost:
            usage["cost_usd"] = None
        return AuditPipelineResult(
            task_id=self.config.task_id,
            phase=self.phase,
            status=self.status,
            repo_stats=deepcopy(self.repo_stats),
            blackboard_notes=board,
            slices=slices,
            signals=signals,
            findings=findings,
            coverage=coverage,
            security_score=score,
            usage=usage,
            agent_nodes=[
                node.model_copy(
                    update={"checkpoint_state": _compact_agent_checkpoint(node.checkpoint_state)}
                )
                if node.status == "completed" and node is not self.root_node
                else node.model_copy(deep=True)
                for node in self.nodes.values()
            ],
            warnings=self.warnings,
            error=self.error,
        )

    async def _sync(self, board: dict | None = None):
        if self.on_state_sync or self.on_checkpoint:
            result = await self._snapshot(board)
            if self.on_state_sync:
                await self.on_state_sync(result)
            return result

    async def _save_orchestrator_checkpoint(self, checkpoint_type: str, checkpoint_name: str):
        async with self.checkpoint_lock:
            board = await self.board.to_snapshot() if self.on_checkpoint else None
            result = await self._sync(board)
            if self.on_checkpoint is None:
                return result
            state = {
                "version": 2,
                "phase": self.phase,
                "status": self.status,
                "repo_stats": deepcopy(self.repo_stats),
                "blackboard": board,
                "p0_signals": sorted(self.p0_signals),
                "warnings": list(self.warnings),
                "budget": self.budget.snapshot(),
                "nodes": {n.agent_id: n.orchestrator_checkpoint() for n in result.agent_nodes},
                "slice_checkpoints": {
                    key: ckpt
                    for key, ckpt in self.slice_checkpoints.items()
                    if board["slices"].get(key, {}).get("status") != "completed"
                    and (self.status != "running" or ckpt.get("status") != "running")
                },
                "architect_completed": self.architect_completed,
                "baseline_completed": self.baseline_completed,
            }
            await self.on_checkpoint(
                {
                    "agent_id": "orchestrator",
                    "agent_name": self.root_node.name,
                    "agent_type": "orchestrator",
                    "parent_agent_id": None,
                    "iteration": sum(n.iterations for n in self.nodes.values()),
                    "status": self.status,
                    "total_tokens": self.budget.usage.total_tokens,
                    "tool_calls": sum(n.tool_calls for n in self.nodes.values()),
                    "findings_count": len(board["findings"]),
                    "checkpoint_type": checkpoint_type,
                    "checkpoint_name": checkpoint_name,
                    "state_data": state,
                }
            )
            self._last_checkpoint_board = {**board, "slices": board["slices"].copy()}
            self._checkpoint_warning_count = len(state["warnings"])
            return result

    async def _restore(self, state: dict):
        if state["blackboard"]["task_id"] != self.config.task_id:
            raise ValueError("Checkpoint belongs to another task")
        self.board = await AuditBlackboard.from_snapshot(state["blackboard"], self.task_dir)
        self._last_checkpoint_board = deepcopy(state["blackboard"])
        self.repo_stats = deepcopy(state.get("repo_stats", {}))
        self.p0_signals = set(state.get("p0_signals", []))
        self.warnings = list(state.get("warnings", []))
        self.nodes.update(
            {
                aid: AgentTreeNodeRecord.model_validate(n)
                for aid, n in state.get("nodes", {}).items()
            }
        )
        self.root_node = self.nodes["orchestrator"]
        self.root_node.status, self.root_node.result_summary = "running", ""
        self.baseline_completed = bool(state.get("baseline_completed"))
        self.architect_completed = bool(state.get("architect_completed"))
        if state.get("budget"):
            self.budget.restore(state["budget"], allow_cap_increase=True)
        self.slice_checkpoints = {
            key: ckpt
            for key, ckpt in state.get("slice_checkpoints", {}).items()
            if ckpt.get("state") and ckpt.get("status") != "completed"
        }
        for aid, node in self.nodes.items():
            ckpt = node.checkpoint_state
            if node.slice_id and not ckpt.get("state"):
                saved = self.slice_checkpoints.get(node.slice_id)
                if saved and saved.get("agent_id") == aid:
                    ckpt = node.checkpoint_state = saved
            if node is self.root_node:
                continue
            if ckpt.get("budget"):
                self.budget.restore(ckpt["budget"], allow_cap_increase=True)
            if node.status in {"completed", "superseded"}:
                node.checkpoint_state = _compact_agent_checkpoint(ckpt, node.status)
                continue
            if ckpt.get("version") == 1 and ckpt.get("state"):
                self.agent_checkpoints[aid] = ckpt
                for fid in ckpt.get("finding_ids", []):
                    self.finding_checkpoints[node.role, fid] = ckpt
        self.budget.account_interrupted_calls()

    async def _save_slice_state(self, item: AuditSlice):
        async with self.checkpoint_lock:
            value = item.model_dump()
            elapsed = self._prior_duration_ms + round((monotonic() - self._run_started) * 1000)
            await self.on_checkpoint(
                {
                    "agent_id": "orchestrator",
                    "agent_name": self.root_node.name,
                    "agent_type": "orchestrator",
                    "status": self.status,
                    "checkpoint_type": "slice_state",
                    "checkpoint_name": f"slice:{item.slice_id}",
                    "state_data": {"version": 2, "phase": self.phase, "slice_id": item.slice_id},
                    "metadata": {
                        "active_duration_ms": elapsed,
                        "blackboard_delta": {"slices": {item.slice_id: value}},
                    },
                }
            )
            if self._last_checkpoint_board is not None:
                self._last_checkpoint_board["slices"][item.slice_id] = value

    async def _baseline(self, stack: AsyncExitStack, scratch: Path):
        database = scratch / "index.sqlite"
        repo = await prepare_in_thread(
            _build_index,
            self.root,
            database,
            exclude_patterns=self.config.exclude_patterns,
            target_files=self.config.target_files,
        )
        self.repo_stats.update(asdict(repo))
        self.index = stack.enter_context(CodeIndex(self.root, database))
        if self.config.target_files is not None or self.config.exclude_patterns:
            self.in_scope_files = self.index.file_paths()
        languages = sorted(repo.languages, key=lambda lang: (-repo.languages[lang], lang))
        if self.config.use_sandbox:
            try:
                selection = await asyncio.to_thread(
                    SandboxImageRouter().route, languages, self.config.engine_mode
                )
                if selection.fallback_notice:
                    await self._warn(selection.fallback_notice)
                sandbox = PersistentSandbox(
                    SandboxSpec(
                        task_id=self.config.task_id,
                        profile=selection.profile,
                        image=selection.image,
                        labels={"deepaudit.run_id": self.config.run_id}
                        if self.config.run_id
                        else {},
                        exclude_patterns=self.config.exclude_patterns,
                    )
                )
                stack.push_async_callback(sandbox.close)
                await sandbox.start(self.root)
                self.sandbox = sandbox
            except (DockerException, OSError, RuntimeError) as exc:
                await self._warn(f"Sandbox unavailable. Continuing with the source index. {exc}")
        lsp = LSPBridge(self.sandbox, primary_languages=languages if self.sandbox else [])
        stack.push_async_callback(lsp.close)
        self.intelligence = CodeIntelligenceService(
            self.index, self.sandbox, lsp=lsp, exclude_patterns=self.config.exclude_patterns
        )
        if self.sandbox is not None:
            self.custom_rules = CustomRuleRunner(self.sandbox)
        if self.baseline_completed:
            # Deep analysis databases are sandbox-local, even when the baseline signals are durable.
            if self.sandbox is not None:
                await self._prepare_taint(languages)
        elif self.sandbox is None:
            self.repo_stats["baseline_sast"] = {
                "tools_executed": [],
                "skipped_reason": "No task sandbox",
            }
        else:
            await self._baseline_scans(languages)
        self.baseline_completed = True
        await self._save_orchestrator_checkpoint("phase", "baseline_complete")

    async def _baseline_scans(self, languages):
        baseline = await BaselineSastRunner(self.sandbox).run(languages)
        self.repo_stats["baseline_sast"] = {
            "tools_executed": baseline.tools_executed,
            "tools_skipped": baseline.tools_skipped,
            "errors": baseline.errors,
            "duration_ms": baseline.duration_ms,
        }
        for signal in baseline.signals:
            if self.in_scope_files is None or signal.file_path in self.in_scope_files:
                await self.board.add_signal(signal)
        for warning in baseline.errors:
            await self._warn(warning)
        await self._prepare_taint(languages)
        if self.taint_ready:
            await self._ingest_taint(await self.taint_backend.run_taint_analysis(self.sandbox))

    async def _prepare_taint(self, languages):
        self.taint_backend = create_taint_backend(self.config.engine_mode)
        if self.taint_backend is not None:
            build = await self.taint_backend.build(self.sandbox, languages)
            self.taint_ready = build.available and build.built
            for warning in [*build.warnings, *build.errors]:
                await self._warn(warning)

    async def _ingest_taint(self, result: TaintBackendResult, *, custom=False):
        for warning in [*result.warnings, *result.errors]:
            await self._warn(warning)
        paths = defaultdict(set)
        for flow in result.flows:
            locations = " -> ".join(
                f"{s['file_path']}:{s['line']} {s['symbol']}" for s in flow.steps
            )
            paths[flow.rule_id, flow.sink_file, flow.sink_line].add(locations)
        known = (await self.board.to_snapshot())["signals"]
        for signal in result.signals:
            if self.in_scope_files is not None and signal.file_path not in self.in_scope_files:
                continue
            evidence = paths[signal.rule_id, signal.file_path, signal.line_start]
            prior = known.get(signal.signal_id)
            previous = prior["message"].splitlines() if prior else []
            if custom and evidence.difference(previous):
                self.p0_signals.add(signal.signal_id)
            if previous or evidence:
                lines = dict.fromkeys([*previous, *signal.message.splitlines(), *sorted(evidence)])
                signal = signal.model_copy(update={"message": "\n".join(lines)})
            await self.board.add_signal(signal)

    async def _agent(
        self,
        role: ModelRole,
        name,
        system_prompt,
        task,
        *,
        parent="orchestrator",
        slice_: AuditSlice | None = None,
        finding_ids=(),
        iterations=50,
        resume_checkpoint: dict | None = None,
    ):
        if self.gateway.fatal_error is not None:
            raise self.gateway.fatal_error
        if self.budget_limited or self.cancel.is_set():
            return
        if resume_checkpoint:
            agent_id = resume_checkpoint["agent_id"]
        else:
            serial = len(self.nodes)
            while f"{role.value}-{serial}" in self.nodes:
                serial += 1
            agent_id = f"{role.value}-{serial}"
        previous = self.nodes.get(agent_id)
        if previous and previous.parent_agent_id in self.nodes:
            parent = previous.parent_agent_id
        if resume_checkpoint and self.config.automatic_resume:
            prior_status = resume_checkpoint.get("status")
            if prior_status == "budget_exhausted":
                self.budget_limited = True
                return
            if prior_status in {"failed", "max_iterations"} and (
                resume_checkpoint.get("auto_retry_count")
                or not resume_checkpoint["state"].get("retryable", True)
            ):
                self.partial = True
                if slice_:
                    slice_.status = "failed"
                    await self.board.add_slice(slice_)
                return
        node = AgentTreeNodeRecord(
            agent_id=agent_id,
            role=role.value,
            name=name,
            parent_agent_id=parent,
            depth=self.nodes[parent].depth + 1,
            slice_id=slice_.slice_id if slice_ else None,
        )
        if previous:
            # A resumed ID represents the latest attempt for supersession ordering.
            del self.nodes[agent_id]
        self.nodes[agent_id] = node
        ctx = AuditToolContext(
            tool_timeout_seconds=self.config.tool_timeout_seconds,
            task_id=self.config.task_id,
            agent_id=agent_id,
            role=role.value,
            project_root=self.root,
            intelligence=self.intelligence,
            blackboard=self.board,
            hard_gate=self.hard_gate,
            sandbox=self.sandbox,
            custom_rule_runner=self.custom_rules,
            taint_backend=self.taint_backend,
            taint_backend_ready=self.taint_ready,
            event_bus=self.bus,
            in_scope_files=self.in_scope_files,
        )
        context = ContextManager(
            system_prompt,
            json.dumps(task, ensure_ascii=False),
            max_context_tokens=128_000,
            max_inline_chars=MAX_INLINE_CHARS,
            max_inline_lines=MAX_INLINE_LINES,
        )
        tools = assignment_tools(
            ctx, slice_, list(finding_ids), self.config.verification_level == "sandbox", context
        )
        attempt = 0
        if resume_checkpoint and self.config.automatic_resume:
            attempt = int(resume_checkpoint.get("auto_retry_count", 0))
            if resume_checkpoint.get("status") in {"failed", "max_iterations"}:
                attempt = 1
        last_point = None
        write_action = None

        async def save(ckpt: dict, *, final: bool = False):
            nonlocal last_point, write_action
            # The runner can finish with text alone. Validate the required submission
            # before replacing the last resumable conversation with a completion marker.
            status = ckpt.get("status", "running")
            if status == "completed" and not final:
                return
            async with self.checkpoint_lock:
                state = ckpt["state"]
                point = (
                    state["iterations"],
                    state["tool_calls"],
                    state["in_flight_write"],
                    status,
                    attempt,
                    len(state["pending"]),
                    state["error"],
                )
                if point == last_point:
                    return
                wrote = last_point is not None and last_point[2] and not state["in_flight_write"]
                if state["in_flight_write"] and state["pending"]:
                    write_action = blackboard_arguments(state["pending"][0]).get("action")
                ckpt.update(
                    status=status,
                    slice_id=node.slice_id,
                    finding_ids=list(finding_ids),
                    auto_retry_count=attempt,
                )
                if status == "completed":
                    ckpt = _compact_agent_checkpoint(ckpt)
                elif shared := self.board.artifacts.referenced_outputs(ckpt["context"]):
                    ckpt["shared_artifacts"] = shared
                node.iterations, node.tool_calls = state["iterations"], state["tool_calls"]
                node.status, node.duration_ms = status, state["duration_ms"]
                node.tokens_used = self.budget.usage_for(agent_id).total_tokens
                node.findings_count = len(
                    {a["finding_id"] for a in state["submitted_artifacts"] if "finding_id" in a}
                )
                node.checkpoint_state = ckpt
                if status == "completed":
                    self.agent_checkpoints.pop(agent_id, None)
                    if slice_:
                        self.slice_checkpoints.pop(slice_.slice_id, None)
                    for fid in finding_ids:
                        self.finding_checkpoints.pop((role.value, fid), None)
                else:
                    self.agent_checkpoints[agent_id] = ckpt
                    if slice_:
                        self.slice_checkpoints[slice_.slice_id] = ckpt
                    for fid in finding_ids:
                        self.finding_checkpoints[role.value, fid] = ckpt
                if self.on_checkpoint:
                    if last_point is None and status == "running":
                        kind = "start"
                    elif status in {"failed", "max_iterations"}:
                        kind = "error"
                    elif status != "running":
                        kind = status
                    elif state["in_flight_write"]:
                        kind = "write_intent"
                    elif wrote:
                        kind = "write_result"
                    else:
                        kind = (
                            "turn"
                            if not last_point or node.iterations != last_point[0]
                            else "tool_result"
                        )
                    metadata = {"slice_id": node.slice_id, "depth": node.depth}
                    if status == "completed":
                        metadata.update(
                            duration_ms=node.duration_ms, result_summary=node.result_summary
                        )
                    if wrote:
                        board = await self.board.to_snapshot()
                        if self._last_checkpoint_board is not None:
                            metadata["blackboard_delta"] = blackboard_delta(
                                self._last_checkpoint_board, board
                            )
                        else:
                            metadata["blackboard"] = board
                        await self._sync(board)
                    await self.on_checkpoint(
                        {
                            "agent_id": agent_id,
                            "agent_name": name,
                            "agent_type": role.value,
                            "parent_agent_id": parent,
                            "iteration": node.iterations,
                            "status": status,
                            "total_tokens": node.tokens_used,
                            "tool_calls": node.tool_calls,
                            "task_usage": self.budget.usage.model_dump(),
                            "findings_count": node.findings_count,
                            "checkpoint_type": kind,
                            "checkpoint_name": f"{role.value}:{node.iterations}",
                            "state_data": ckpt,
                            "metadata": metadata,
                        }
                    )
                    if wrote:
                        self._last_checkpoint_board = {**board, "slices": board["slices"].copy()}
                last_point = point

        runner = AgentRunner(
            AgentConfig(
                agent_id=agent_id,
                task_id=self.config.task_id,
                role=role,
                name=name,
                system_prompt=system_prompt,
                max_iterations=iterations,
                timeout_seconds=self.config.agent_timeout_seconds,
                require_terminal_tool=True,
            ),
            self.gateway,
            self.bus,
            tools,
            context=context,
            cancel_event=self.cancel,
            phase=self.phase,
            on_checkpoint=save,
        )

        async def execute(checkpoint, *, manual_resume=False):
            if not checkpoint:
                return await runner.run()
            saved = checkpoint["state"]
            if (
                checkpoint.get("shared_artifacts")
                and self.board.artifacts.checkpoint_outputs is not None
            ):
                self.board.artifacts.checkpoint_outputs.update(checkpoint["shared_artifacts"])
            wrap_up = (
                checkpoint.get("status") == "max_iterations" or saved["iterations"] >= iterations
            )
            runner.config.max_iterations = (
                max(iterations, saved["iterations"] + 4) if wrap_up else iterations
            )
            runner.config.timeout_seconds = (
                self.config.agent_timeout_seconds + saved.get("duration_ms", 0) / 1000
            )
            # Keep the saved evidence and tool-call history, using this worker's
            # role instructions and the test inventory of the restored workspace.
            history = checkpoint["context"]["messages"]
            initial = history[1]
            if role == ModelRole.VERIFIER:
                assignment = json.loads(initial["content"])
                assignment.update(
                    candidate_test_files=task["candidate_test_files"],
                    sandbox_available=task["sandbox_available"],
                    sandbox_tests_available=task["sandbox_tests_available"],
                )
                initial = {**initial, "content": json.dumps(assignment, ensure_ascii=False)}
            checkpoint = {
                **checkpoint,
                "context": {
                    **checkpoint["context"],
                    "messages": [
                        {**history[0], "content": system_prompt},
                        initial,
                        *history[2:],
                    ],
                },
            }
            legacy_tools = ()
            if role == ModelRole.HUNTER and any(
                c["function"]["name"] == "submit_artifact" for c in saved.get("pending", ())
            ):
                legacy_tools = (_AssignedSubmission(ctx, slice_, [], None),)
            return await runner.resume_from_checkpoint(
                checkpoint,
                allow_cap_increase=True,
                wrap_up=wrap_up,
                skip_interrupted_write=manual_resume,
                pending_tools=legacy_tools,
            )

        try:
            if slice_:
                slice_.status, slice_.assigned_agent_id = "running", agent_id
                await self.board.add_slice(slice_)
                await self._event("slice_update", name, **slice_.model_dump())
            result = await execute(
                resume_checkpoint, manual_resume=not self.config.automatic_resume
            )
            checkpoint = result.checkpoint
            await save(checkpoint)
            state = checkpoint["state"]
            if (
                result.status in {"failed", "max_iterations"}
                and not attempt
                and self.config.max_auto_retries >= 1
                and not self.cancel.is_set()
                and self.gateway.fatal_error is None
                and not self.budget_limited
                and not state["in_flight_write"]
                and state.get("retryable", True)
                and is_recoverable_error(result.error or "")
            ):
                attempt = 1
                await save({**checkpoint, "auto_retry_count": attempt})
                await self._warn(
                    f"{name}: 执行中断 ({result.error or result.status})，正在从检查点自动断点重试 (1/1)"
                )
                result = await execute(checkpoint)
            node.status = result.status
            node.result_summary = result.error or result.final_text
            if result.status == "failed" and self.gateway.fatal_error is not None:
                raise self.gateway.fatal_error
            artifacts = result.submitted_artifacts
            required = {
                "architect": "architecture_plan",
                "hunter": "slice_complete",
                "critic": "critic_review",
                "verifier": "verification_record",
            }[role.value]
            submitted = [a for a in artifacts if a["artifact_type"] == required]
            if node.status == "completed" and len(submitted) < (len(finding_ids) or 1):
                node.status, node.result_summary = (
                    "failed",
                    f"Missing required {required} submission",
                )
            if submitted and node.status == "completed":
                node.result_summary = submitted[-1].get("summary", node.result_summary)
            if node.status == "budget_exhausted":
                self.budget_limited = True
            elif node.status not in {"completed", "cancelled"}:
                self.partial = True
                await self._warn(f"{name}: {node.result_summary or node.status}")
        except asyncio.CancelledError:
            node.status, node.result_summary = "cancelled", "Interrupted"
            raise
        except Exception as exc:
            node.status, node.result_summary = "failed", str(exc)
            raise
        finally:
            checkpoint = runner.checkpoint
            checkpoint["status"] = node.status
            await save(checkpoint, final=True)
            state = checkpoint["state"]
            artifacts = state["submitted_artifacts"]
            if slice_:
                completed = next(
                    (a for a in artifacts if a["artifact_type"] == "slice_complete"), None
                )
                if completed is None:
                    # Cancellation can land after the board write but before AgentRunner journals
                    # the tool result. Preserve committed work and its real finding count.
                    snapshot = await self.board.to_snapshot()
                    stored = snapshot["slices"][slice_.slice_id]
                    if stored["status"] == "completed":
                        completed = stored
                    slice_.findings_count = sum(
                        f["slice_id"] == slice_.slice_id for f in snapshot["findings"].values()
                    )
                if completed is not None:
                    slice_.status, slice_.findings_count = "completed", completed["findings_count"]
                else:
                    slice_.status = {
                        "budget_exhausted": "skipped_budget",
                        "cancelled": "pending",
                    }.get(node.status, "failed")
                slice_.duration_ms = node.duration_ms
                await self.board.add_slice(slice_)
                await self._event("slice_update", name, **slice_.model_dump())

    async def _architect(self):
        snapshot = await self.board.to_snapshot()
        if self.architect_completed and snapshot["slices"]:
            self.slices = sorted(
                (AuditSlice.model_validate(s) for s in snapshot["slices"].values()),
                key=lambda s: s.priority,
            )
            active = sum(s.status != "skipped_budget" for s in self.slices)
            active_variants = sum(
                s.status != "skipped_budget" and s.slice_type == "variant_expansion"
                for s in self.slices
            )
            for item in self.slices:
                if item.status in {"failed", "running"}:
                    item.status = "pending"
                elif (
                    item.status == "skipped_budget"
                    and (self.slicer.cap is None or active < self.slicer.cap)
                    and (
                        item.slice_type != "variant_expansion"
                        or active_variants < MAX_VARIANT_SLICES
                    )
                ):
                    item.status = "pending"
                    active += 1
                    active_variants += item.slice_type == "variant_expansion"
                await self.board.add_slice(item)
            await self._save_orchestrator_checkpoint("phase", "architect_complete")
            return
        architect = next(
            (c for c in self.agent_checkpoints.values() if c["role"] == "architect"), None
        )
        task = {
            "task": "Map this repository's external inputs and defenses, then propose review slices.",
            "languages": self.repo_stats["languages"],
            "sandbox_available": self.sandbox is not None,
        }
        if self.config.target_vulnerabilities:
            task["target_vulnerabilities"] = self.config.target_vulnerabilities
        if not any(n.role == "architect" and n.status == "completed" for n in self.nodes.values()):
            await self._agent(
                ModelRole.ARCHITECT,
                "Architect",
                ARCHITECT_SYSTEM_PROMPT,
                task,
                iterations=30,
                resume_checkpoint=architect,
            )
        snapshot = await self.board.to_snapshot()
        custom = CustomTaintSpec.model_validate(snapshot["taint_spec"])
        if self.taint_ready and (custom.sources or custom.sinks or custom.sanitizers):
            try:
                spec = ProjectTaintSpec.model_validate(custom)
            except ValueError as exc:
                await self._warn(f"Unusable custom taint specification: {exc}")
            else:
                await self._ingest_taint(
                    await self.taint_backend.run_taint_analysis(self.sandbox, spec), custom=True
                )
                snapshot = await self.board.to_snapshot()
        self.slices = await self.index.read_in_thread(
            self.slicer.plan,
            (SastSignal.model_validate(s) for s in snapshot["signals"].values()),
            (AuditSlice.model_validate(s) for s in snapshot["slices"].values()),
            p0_signals=self.p0_signals,
            target_files=self.in_scope_files if self.config.target_files else None,
        )
        if self.budget_limited:
            for item in self.slices:
                item.status = "skipped_budget"
        # Replace the proposal set atomically between phases. Merged/renamed proposals must
        # not survive as phantom pending work. Artifact handles remain in the same task directory.
        snapshot["slices"] = {s.slice_id: s.model_dump() for s in self.slices}
        artifacts = self.board.artifacts
        self.board = await AuditBlackboard.from_snapshot(snapshot, self.task_dir)
        self.board.artifacts = artifacts
        # The deterministic planner also produces a usable plan when an Architect falls back.
        self.architect_completed = not self.budget_limited and not self.cancel.is_set()
        await self._save_orchestrator_checkpoint("phase", "architect_complete")

    async def _pool(self, items: Iterable, work: Callable[..., Awaitable[None]]):
        queue = iter(items)

        async def bounded(first):
            async with self.slots:
                for item in chain((first,), queue):
                    if (
                        self.cancel.is_set()
                        or self.budget_limited
                        or self.gateway.fatal_error is not None
                    ):
                        return
                    await work(item)

        try:
            async with asyncio.TaskGroup() as group:
                for item in islice(queue, self.config.max_concurrency):
                    group.create_task(bounded(item))
        except ExceptionGroup:
            # TaskGroup has cancelled and joined the siblings. Report the first provider failure.
            if self.gateway.fatal_error is not None:
                raise self.gateway.fatal_error from None
            raise

    async def _packet(self, items):
        """Keep large assignments accessible through the existing paginated artifact tool."""
        saved = await self.board.artifacts.store_output(
            json.dumps(items, ensure_ascii=False, indent=2)
        )
        if saved.artifact_id:
            return {
                "artifact_id": saved.artifact_id,
                "total_lines": saved.total_lines,
                "preview": saved.preview,
            }
        return items

    async def _hunters(self):
        snapshot = await self.board.to_snapshot()

        async def hunt(item):
            parent, slice_ = item
            digest = await self.board.render_prompt_digest(relevant_files=slice_.target_files)
            signals = [snapshot["signals"][s] for s in slice_.signal_ids]
            task = {
                "blackboard_digest": digest,
                "slice": slice_.model_dump(
                    include={"slice_id", "slice_type", "title", "priority", "target_files"}
                ),
                "entry_points": await self._packet(slice_.entry_points),
                "signals": await self._packet(signals),
            }
            if self.config.target_vulnerabilities:
                task["target_vulnerabilities"] = self.config.target_vulnerabilities
            await self._agent(
                ModelRole.HUNTER,
                slice_.title,
                HUNTER_SYSTEM_PROMPTS[slice_.slice_type],
                task,
                parent=parent,
                slice_=slice_,
                iterations=50,
                resume_checkpoint=self.slice_checkpoints.get(slice_.slice_id),
            )

        async def hunt_group(assignments):
            completed = 0

            async def hunt_and_save(item):
                nonlocal completed
                try:
                    await hunt(item)
                finally:
                    completed += 1
                    if (
                        not self.on_checkpoint
                        or item[1].status != "completed"
                        or len(self.warnings) != self._checkpoint_warning_count
                        or completed in (1, len(assignments))
                        or completed % _FULL_SLICE_INTERVAL == 0
                    ):
                        await self._save_orchestrator_checkpoint(
                            "slice", f"slice:{item[1].slice_id}"
                        )
                    else:
                        await self._save_slice_state(item[1])

            await self._pool(assignments, hunt_and_save)

        await hunt_group([("orchestrator", s) for s in self.slices if s.status == "pending"])
        snapshot = await self.board.to_snapshot()
        variants = await asyncio.to_thread(self.slicer.variants, snapshot, self.slices)
        for _, item in variants:
            await self.board.add_slice(item)
        await hunt_group([(p, s) for p, s in variants if s.status == "pending"])

    async def _review(self, *, verify: bool):
        if verify and not self.config.enable_verifier:
            return
        snapshot = await self.board.to_snapshot()
        findings = sorted(
            (f for f in snapshot["findings"].values() if f["hard_gate_passed"]),
            key=lambda f: f["finding_id"],
        )
        size = 1
        if verify:
            findings = [
                f
                for f in findings
                if f["critic_verdict"] in {"accepted", "downgraded"}
                and f["verification_status"] != "confirmed"
            ]
        else:
            findings = [f for f in findings if f["critic_verdict"] is None]
        candidate_tests = {}
        if verify and findings:
            tests = [
                PurePosixPath(path) for path in self.index.file_paths() if TEST_PATH.search(path)
            ]
            candidate_tests = {
                path: _candidate_test_files(path, tests)
                for path in {f["file_path"] for f in findings}
            }

        async def review(batch):
            ids = [f["finding_id"] for f in batch]
            role = "verifier" if verify else "critic"
            checkpoint = self.finding_checkpoints.get((role, ids[0]))
            if checkpoint:
                submitted = {
                    a.get("finding_id") for a in checkpoint["state"]["submitted_artifacts"]
                }
                if set(checkpoint["finding_ids"]) - submitted != set(ids):
                    checkpoint = None
            files = {step["file_path"] for f in batch for step in f["evidence_chain"]}
            digest = await self.board.render_prompt_digest(relevant_files=files)
            task = {
                "finding_ids": ids,
                "blackboard_digest": digest,
                "findings": await self._packet(batch),
            }
            if verify:
                sandbox_dynamic = (
                    self.sandbox is not None and self.config.verification_level == "sandbox"
                )
                task["candidate_test_files"] = candidate_tests[batch[0]["file_path"]]
                task["sandbox_available"] = sandbox_dynamic
                task["sandbox_tests_available"] = sandbox_dynamic
                await self._agent(
                    ModelRole.VERIFIER,
                    "Verify " + ids[0],
                    VERIFIER_SYSTEM_PROMPT,
                    task,
                    finding_ids=ids,
                    iterations=40,
                    resume_checkpoint=checkpoint,
                )
            else:
                live_board = await self.board.to_snapshot()
                live_by_file = defaultdict(list)
                for candidate in sorted(
                    (f for f in live_board["findings"].values() if f["hard_gate_passed"]),
                    key=lambda f: f["finding_id"],
                ):
                    live_by_file[candidate["file_path"]].append(candidate)
                task["related_candidates"] = await self._packet(
                    [
                        {
                            "finding_id": f["finding_id"],
                            "file_path": f["file_path"],
                            "line_start": f.get("line_start"),
                            "line_end": f.get("line_end"),
                            "symbol_name": f["symbol_name"],
                            "cwe_id": f.get("cwe_id"),
                            "vulnerability_type": f.get("vulnerability_type"),
                            "title": f.get("title"),
                            "critic_verdict": f.get("critic_verdict"),
                        }
                        for path in sorted(files)
                        for f in live_by_file[path]
                        if f["finding_id"] not in ids
                    ]
                )
                await self._agent(
                    ModelRole.CRITIC,
                    "Review " + ", ".join(ids),
                    CRITIC_SYSTEM_PROMPT,
                    task,
                    finding_ids=ids,
                    iterations=max(30, 15 * len(ids)),
                    resume_checkpoint=checkpoint,
                )

        async def review_and_save(batch):
            try:
                await review(batch)
            finally:
                await self._save_orchestrator_checkpoint(
                    "review", "verify_finding" if verify else "critic_batch"
                )

        if verify:
            await self._pool(
                (findings[i : i + size] for i in range(0, len(findings), size)), review_and_save
            )
        else:
            # Serialize same-file Critic reviews so concurrent Critics never mutually reject duplicates,
            # while keeping distinct files fully parallel across max_concurrency workers.
            pending_by_file = defaultdict(list)
            for finding in findings:
                pending_by_file[finding["file_path"]].append(finding)

            async def review_file_group(file_findings):
                for i in range(0, len(file_findings), size):
                    if self.cancel.is_set() or self.budget_limited:
                        return
                    await review_and_save(file_findings[i : i + size])

            await self._pool(
                (pending_by_file[path] for path in sorted(pending_by_file)),
                review_file_group,
            )

    async def _phases(self, stack, scratch):
        for phase in ("baseline", "architect", "hunting", "critic", "verification"):
            if self.cancel.is_set():
                self.status = "cancelled"
                return
            self.phase = phase
            await self._event("progress", phase)
            if phase == "baseline":
                await self._baseline(stack, scratch)
            elif phase == "architect":
                await self._architect()
            elif phase == "hunting":
                await self._hunters()
            else:
                await self._review(verify=phase == "verification")
            if self.on_checkpoint and phase in {"hunting", "critic", "verification"}:
                await self._save_orchestrator_checkpoint("phase", f"{phase}_complete")
        self.status = (
            "budget_exhausted"
            if self.budget_limited
            else "partial"
            if self.partial
            else "completed"
        )

    async def _drive(self, stack, scratch):
        if self.cancel.is_set():
            self.status = "cancelled"
            return
        work = asyncio.create_task(self._phases(stack, scratch))
        stop = asyncio.create_task(self.cancel.wait())
        try:
            done, _ = await asyncio.wait(
                (work, stop),
                timeout=self.config.timeout_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if work in done:
                work.result()
            if self.cancel.is_set():
                self.status = "cancelled"
            elif not done:
                self.status, self.error = "timed_out", "Task time limit exceeded"
        finally:
            work.cancel()
            stop.cancel()
            await asyncio.gather(work, stop, return_exceptions=True)

    async def run(self) -> AuditPipelineResult:
        if self.started:
            raise RuntimeError("An audit orchestrator owns a single task run")
        self.started = True
        self._run_started = monotonic()
        with TemporaryDirectory(prefix="deepaudit-pipeline-") as temp:
            scratch = Path(temp)
            self.task_dir = self.config.task_dir or scratch
            self.board = AuditBlackboard(self.config.task_id, self.task_dir)
            if self.config.resume_state:
                await self._restore(self.config.resume_state)
            self._prior_duration_ms = self.root_node.duration_ms
            if self.on_checkpoint or self.config.resume_state:
                self.board.artifacts.checkpoint_outputs = {}
            resources = AsyncExitStack()
            try:
                try:
                    await self._drive(resources, scratch)
                finally:
                    cleanup = asyncio.create_task(resources.aclose())
                    try:
                        await asyncio.shield(cleanup)
                    finally:
                        await cleanup
            except asyncio.CancelledError:
                self.status = "cancelled"
                raise
            except Exception as exc:
                self.status, self.error = "failed", str(exc) or type(exc).__name__
                if not (self.config.raise_on_error and isinstance(exc, FatalLLMError)):
                    await self._event("error", self.error)
                if self.config.raise_on_error:
                    raise
            finally:
                if self.budget_limited:
                    snapshot = await self.board.to_snapshot()
                    for item in snapshot["slices"].values():
                        if item["status"] == "pending":
                            await self.board.add_slice(
                                AuditSlice.model_validate({**item, "status": "skipped_budget"})
                            )
                self.phase = "reporting"
                self.root_node.status = self.status
                self.root_node.duration_ms = self._prior_duration_ms + round(
                    (monotonic() - self._run_started) * 1000
                )
                self._run_started = None
                kind = {
                    "failed": "error",
                    "partial": "error",
                    "timed_out": "error",
                    "budget_exhausted": "budget_exhausted",
                    "cancelled": "cancelled",
                }.get(self.status, "final")
                result = (
                    await self._save_orchestrator_checkpoint(kind, self.status)
                    or await self._snapshot()
                )
                if self.status != "failed" or not self.config.raise_on_error:
                    await self.bus.publish(
                        TaskCompleteEvent(
                            task_id=self.config.task_id,
                            agent_id=self.root_node.agent_id,
                            agent_role="orchestrator",
                            phase=self.phase,
                            message=self.root_node.result_summary,
                            payload={
                                "status": self.status,
                                "coverage": result.coverage.model_dump(),
                                "usage": result.usage.model_dump(),
                                "security_score": result.security_score,
                            },
                        )
                    )
        return result
