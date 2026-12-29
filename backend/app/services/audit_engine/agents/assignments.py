"""Bind the existing role tools to one slice or one independent review assignment."""

import json
import re
from pathlib import PurePosixPath
from typing import Any, Literal, get_args

from pydantic import Field, field_validator

from ..blackboard import AuditSlice
from ..intelligence.search import workspace_path
from ..runtime import ContextManager, ToolExecutionResult
from ..runtime.context import ArtifactPage
from ..runtime.tool_protocol import BaseAuditTool
from ..tools import AuditToolContext, build_tools_for_role
from ..tools._base import NonEmpty, ToolArgs
from ..tools.blackboard import (
    ArchitectBlackboardArgs,
    BlackboardOpsTool,
    HunterBlackboardArgs,
    ReadArtifactArgs,
    ReadArtifactTool,
    ReadBlackboardArgs,
)
from ..tools.sandbox import SandboxExecArgs, SandboxExecTool, SandboxHttpArgs, SandboxHttpTool
from ..tools.submissions import (
    CriticReview,
    FindingInput,
    HunterSubmission,
    SliceComplete,
    Submission,
    SubmitArtifactTool,
    VerificationRecord,
    VerifierSubmission,
    authored_custom_signal_ids,
)

_PYTEST_RAN = re.compile(r"\b[1-9]\d* (?:passed|failed)\b")
_NODE_TEST_RAN = re.compile(r"(?m)^(?:[#ℹ]\s+)?(?:pass|fail) [1-9]\d*\s*$")
_MAX_OBSERVATION_CHARS = 16_000


def _bounded_output(text: str) -> str:
    if len(text) <= _MAX_OBSERVATION_CHARS:
        return text
    return text[:_MAX_OBSERVATION_CHARS] + "\n... [truncated]"


def _valid_regression_record(test_path: str, record: dict[str, Any]) -> bool:
    suffix = PurePosixPath(test_path).suffix
    pattern = (
        _PYTEST_RAN
        if suffix == ".py"
        else _NODE_TEST_RAN
        if suffix in {".js", ".cjs", ".mjs"}
        else None
    )
    return (
        pattern is not None
        and record.get("exit_code") in (0, 1)
        and not record.get("timed_out")
        and not record.get("truncated")
        and bool(pattern.search(record.get("stdout") or ""))
    )


def _valid_dynamic_record(record: dict[str, Any]) -> bool:
    if record.get("timed_out"):
        return False
    exit_code = record.get("exit_code")
    if exit_code in (126, 127):
        return False
    return (
        exit_code == 0
        or bool((record.get("stdout") or "").strip())
        or bool((record.get("stderr") or "").strip())
    )


class _IndexSearch(ToolArgs):
    """Schema for sandbox-free FTS code search (never advertises rg-only options)."""

    mode: Literal["fts"] = "fts"
    query: NonEmpty
    language: str | None = Field(None, description="Filter the full-text symbol index by language.")
    max_results: int = Field(50, ge=0)


class _StaticVerificationPayload(ToolArgs):
    finding_id: NonEmpty
    verification_tier: Literal["tier_c_static"] = "tier_c_static"
    verification_status: Literal["confirmed", "inconclusive"]
    remediation_guide: str = Field(
        "",
        description="Specific remediation guidance (required when verification_status is confirmed).",
    )
    fix_diff: str = Field(
        "",
        description="Minimal unified fix diff against the cited source (required when verification_status is confirmed).",
    )

    @field_validator("remediation_guide", "fix_diff", mode="before")
    @classmethod
    def _none_to_empty_str(cls, value: Any) -> Any:
        return "" if value is None else value


class _SandboxVerificationPayload(ToolArgs):
    finding_id: NonEmpty
    verification_tier: Literal["tier_a_poc", "tier_b_script", "tier_c_static"]
    verification_status: Literal["confirmed", "inconclusive"]
    poc_script: str | None = Field(
        None,
        description=(
            "Reproducible Tier A/B PoC or verification script executed in the sandbox "
            "(omit for tier_c_static)."
        ),
    )
    poc_output: str | None = Field(
        None,
        description=(
            "Observed stdout/stderr or loopback HTTP response from sandbox_exec/sandbox_http "
            "(omit for tier_c_static)."
        ),
    )
    reproduction_steps: list[str] = Field(
        default_factory=list,
        description=(
            "Ordered steps to reproduce the dynamic verification in the sandbox "
            "(for tier_a_poc/tier_b_script; omit for tier_c_static)."
        ),
    )
    remediation_guide: str = Field(
        "",
        description="Specific remediation guidance (required when verification_status is confirmed).",
    )
    fix_diff: str = Field(
        "",
        description="Minimal unified fix diff against the cited source (required when verification_status is confirmed).",
    )

    @field_validator("remediation_guide", "fix_diff", mode="before")
    @classmethod
    def _none_to_empty_str(cls, value: Any) -> Any:
        return "" if value is None else value

    @field_validator("reproduction_steps", mode="before")
    @classmethod
    def _none_to_empty_list(cls, value: Any) -> Any:
        return [] if value is None else value


class _StaticVerifierSubmission(ToolArgs):
    artifact_type: Literal["verification_record"]
    payload: _StaticVerificationPayload


class _SandboxVerifierSubmission(ToolArgs):
    artifact_type: Literal["verification_record"]
    payload: _SandboxVerificationPayload


class _ArtifactArgs(ReadArtifactArgs, ArtifactPage):
    pass


class _ArtifactReader(ReadArtifactTool):
    description = (
        "Read an artifact. Use offset_lines/limit_lines for shared source results and "
        "offset/limit in characters for compacted conversation history."
    )
    args_model = _ArtifactArgs

    def __init__(self, ctx, context):
        super().__init__(ctx)
        self.context = context

    async def execute(self, args: _ArtifactArgs) -> ToolExecutionResult:
        try:
            return await self.context.artifact_reader.execute(args)
        except KeyError:
            return await super().execute(args)


class _SandboxEvidence:
    """Tracks real dynamic sandbox observations produced by a Verifier run."""

    def __init__(self, context: ContextManager | None = None):
        self.context = context
        self.exec_observations: list[dict[str, Any]] = []
        self.http_observations: list[dict[str, Any]] = []
        self.last_script: str | None = None
        self.last_output: str | None = None
        self._synced_context = False

    def record_exec(
        self, args: SandboxExecArgs, record: dict[str, Any], *, test_path: str | None = None
    ) -> None:
        self._sync_from_context()
        raw_json = json.dumps(record, ensure_ascii=False)
        if test_path is not None:
            if _valid_regression_record(test_path, record):
                output = _bounded_output(f"{test_path}\n{raw_json}")
                self.exec_observations.append(
                    {"kind": "regression_test", "test_path": test_path, "output": output}
                )
                self.last_output = output
            return
        if _valid_dynamic_record(record):
            output = _bounded_output(raw_json)
            kind = "script" if args.script_content is not None else "command"
            self.exec_observations.append({"kind": kind, "output": output})
            self.last_output = output
            if args.script_content and args.script_content.strip():
                self.last_script = args.script_content

    def record_http(self, args: SandboxHttpArgs, response: dict[str, Any]) -> None:
        self._sync_from_context()
        raw_json = json.dumps(response, ensure_ascii=False)
        output = _bounded_output(
            f"{args.method} http://127.0.0.1:{args.port}{args.path}\n{raw_json}"
        )
        self.http_observations.append(
            {
                "kind": "http",
                "method": args.method,
                "path": args.path,
                "port": args.port,
                "output": output,
            }
        )
        self.last_output = output

    def _sync_from_context(self) -> None:
        if self._synced_context or self.context is None:
            return
        self._synced_context = True
        calls: dict[str, tuple[str, dict[str, Any]]] = {}
        for message in self.context.messages:
            if message.get("role") == "assistant":
                for call in message.get("tool_calls") or ():
                    fn = call.get("function") or {}
                    name = fn.get("name")
                    if name not in {"sandbox_exec", "sandbox_http"}:
                        continue
                    raw_args = fn.get("arguments")
                    parsed_args: dict[str, Any] = {}
                    if isinstance(raw_args, dict):
                        parsed_args = raw_args
                    elif isinstance(raw_args, str):
                        try:
                            loaded = json.loads(raw_args)
                            if isinstance(loaded, dict):
                                parsed_args = loaded
                        except ValueError:
                            parsed_args = {}
                    if call_id := call.get("id"):
                        calls[call_id] = (name, parsed_args)
            elif message.get("role") == "tool":
                entry = calls.get(message.get("tool_call_id") or "")
                if entry is None:
                    continue
                name, call_args = entry
                content = message.get("content") or ""
                try:
                    data = json.loads(content)
                except ValueError:
                    continue
                if not isinstance(data, dict) or "error" in data:
                    continue
                if name == "sandbox_http":
                    if any(key in data for key in ("status", "raw", "artifact_id")):
                        method = call_args.get("method", "GET")
                        port = call_args.get("port", "")
                        path = call_args.get("path", "")
                        output = _bounded_output(
                            f"{method} http://127.0.0.1:{port}{path}\n{content}"
                        )
                        self.http_observations.append({"kind": "http", "output": output})
                        self.last_output = output
                elif name == "sandbox_exec":
                    raw_test = call_args.get("test_path")
                    if isinstance(raw_test, str) and raw_test.strip():
                        try:
                            norm_test = workspace_path(raw_test)
                        except ValueError:
                            continue
                        if "exit_code" in data and _valid_regression_record(norm_test, data):
                            output = _bounded_output(f"{norm_test}\n{content}")
                            self.exec_observations.append(
                                {
                                    "kind": "regression_test",
                                    "test_path": norm_test,
                                    "output": output,
                                }
                            )
                            self.last_output = output
                    elif "artifact_id" in data or (
                        "exit_code" in data and _valid_dynamic_record(data)
                    ):
                        script = call_args.get("script_content")
                        kind = "script" if isinstance(script, str) and script.strip() else "command"
                        output = _bounded_output(content)
                        self.exec_observations.append({"kind": kind, "output": output})
                        self.last_output = output
                        if kind == "script":
                            self.last_script = script

    @property
    def has_tier_b(self) -> bool:
        self._sync_from_context()
        return bool(self.exec_observations or self.http_observations)

    @property
    def has_tier_a(self) -> bool:
        self._sync_from_context()
        return bool(self.http_observations) or any(
            obs["kind"] in {"script", "command"} for obs in self.exec_observations
        )

    @property
    def latest_observation(self) -> str | None:
        self._sync_from_context()
        return self.last_output

    @property
    def latest_script(self) -> str | None:
        self._sync_from_context()
        return self.last_script


class _ObservedSandboxExec(SandboxExecTool):
    def __init__(self, ctx: AuditToolContext, evidence: _SandboxEvidence):
        super().__init__(ctx)
        self.evidence = evidence

    async def execute(self, args: SandboxExecArgs) -> ToolExecutionResult:
        record, test_path, result = await self._run_exec(args)
        if not result.is_error and record is not None:
            self.evidence.record_exec(args, record, test_path=test_path)
        return result


class _ObservedSandboxHttp(SandboxHttpTool):
    def __init__(self, ctx: AuditToolContext, evidence: _SandboxEvidence):
        super().__init__(ctx)
        self.evidence = evidence

    async def execute(self, args: SandboxHttpArgs) -> ToolExecutionResult:
        response, result = await self._run_http(args)
        if not result.is_error and response is not None:
            self.evidence.record_http(args, response)
        return result


async def _can_triage(ctx: AuditToolContext, slice_: AuditSlice, signal_ids: set[str]) -> bool:
    extra = signal_ids.difference(slice_.signal_ids)
    if not extra:
        return True
    snapshot = await ctx.blackboard.to_snapshot()
    target_files = set(slice_.target_files)
    return all(
        snapshot["signals"].get(sid, {}).get("file_path") in target_files
        for sid in extra - authored_custom_signal_ids(snapshot, ctx.agent_id)
    )


class _AssignedSubmission(SubmitArtifactTool):
    def __init__(self, ctx, slice_, finding_ids, evidence: _SandboxEvidence | None = None):
        super().__init__(ctx)
        self.slice = slice_
        self.remaining = set(finding_ids)
        self.evidence = evidence
        if ctx.role == "verifier":
            self.args_model = (
                _SandboxVerifierSubmission if evidence is not None else _StaticVerifierSubmission
            )

    def to_openai_schema(self) -> dict:
        schema = super().to_openai_schema()
        if self.ctx.role == "verifier":
            defs = schema.get("function", {}).get("parameters", {}).get("$defs", {})
            for payload_schema in defs.values():
                if isinstance(payload_schema, dict) and "properties" in payload_schema:
                    payload_schema["required"] = [
                        "finding_id",
                        "verification_tier",
                        "verification_status",
                        "remediation_guide",
                        "fix_diff",
                    ]
                    for opt in ("remediation_guide", "fix_diff"):
                        if opt in payload_schema["properties"]:
                            payload_schema["properties"][opt].pop("default", None)
        return schema

    async def execute(self, args: Submission) -> ToolExecutionResult:
        if isinstance(args, (_StaticVerifierSubmission, _SandboxVerifierSubmission)):
            # Convert exact role schema into canonical VerifierSubmission for parent persistence.
            raw = args.payload
            record_kwargs: dict[str, Any] = {
                "finding_id": raw.finding_id,
                "verification_tier": raw.verification_tier,
                "verification_status": raw.verification_status,
                "remediation_guide": raw.remediation_guide.strip()
                if raw.remediation_guide and raw.remediation_guide.strip()
                else None,
                "fix_diff": raw.fix_diff if raw.fix_diff and raw.fix_diff.strip() else None,
            }
            if isinstance(raw, _SandboxVerificationPayload):
                if raw.poc_script and raw.poc_script.strip():
                    record_kwargs["poc_script"] = raw.poc_script
                if raw.poc_output and raw.poc_output.strip():
                    record_kwargs["poc_output"] = raw.poc_output
                steps = [step.strip() for step in raw.reproduction_steps if step.strip()]
                if steps:
                    record_kwargs["reproduction_steps"] = steps
            args = VerifierSubmission(
                artifact_type="verification_record",
                payload=VerificationRecord(**record_kwargs),
            )
            orig_model = self.args_model
            self.args_model = VerifierSubmission
            try:
                return await self._execute_canonical(args)
            finally:
                self.args_model = orig_model
        return await self._execute_canonical(args)

    async def _execute_canonical(self, args: Submission) -> ToolExecutionResult:
        payload = args.payload
        if isinstance(payload, (FindingInput, SliceComplete)):
            if payload.slice_id is not None and payload.slice_id != self.slice.slice_id:
                return ToolExecutionResult.failure("wrong_slice", "Use your assigned slice_id.")
            payload.slice_id = self.slice.slice_id
            if isinstance(payload, FindingInput):
                chain = payload.evidence_chain
                if (
                    chain[0].role != "source"
                    or chain[-1].role != "sink"
                    or [step.step for step in chain] != sorted(step.step for step in chain)
                ):
                    return ToolExecutionResult.failure(
                        "incomplete_chain",
                        "Order the cited hops from the external source to the sink.",
                    )
            elif not await _can_triage(
                self.ctx, self.slice, {t.signal_id for t in payload.triaged_signals}
            ):
                return ToolExecutionResult.failure(
                    "wrong_signal",
                    "Triage assigned signals, signals in your target files, or signals from your custom rules.",
                )
        if isinstance(payload, (CriticReview, VerificationRecord)):
            if payload.finding_id not in self.remaining:
                return ToolExecutionResult.failure(
                    "wrong_finding", "Choose an outstanding assigned finding."
                )
            if isinstance(payload, VerificationRecord):
                if payload.verification_status not in {"confirmed", "inconclusive"}:
                    return ToolExecutionResult.failure(
                        "invalid_status", "Choose confirmed or inconclusive."
                    )
                if payload.verification_tier == "tier_c_static":
                    if payload.poc_script or payload.reproduction_steps or payload.poc_output:
                        return ToolExecutionResult.failure(
                            "invalid_evidence",
                            "Omit poc_script, poc_output, and reproduction_steps for tier_c_static; "
                            "pass only finding_id, verification_tier, verification_status, "
                            "remediation_guide, and fix_diff.",
                        )
                elif payload.verification_tier == "tier_b_script":
                    if not (self.evidence and self.evidence.has_tier_b):
                        return ToolExecutionResult.failure(
                            "unsupported_tier",
                            "Use the tier supported by observed sandbox evidence "
                            "(run sandbox_exec first, or submit tier_c_static).",
                        )
                    if not payload.poc_output and self.evidence.latest_observation:
                        payload.poc_output = self.evidence.latest_observation
                    if not payload.poc_script and self.evidence.latest_script:
                        payload.poc_script = self.evidence.latest_script
                elif payload.verification_tier == "tier_a_poc":
                    if not (self.evidence and self.evidence.has_tier_a):
                        return ToolExecutionResult.failure(
                            "unsupported_tier",
                            "Use the tier supported by observed sandbox evidence "
                            "(run a dynamic PoC via sandbox_exec script/command or sandbox_http first, "
                            "or submit tier_b_script / tier_c_static).",
                        )
                    if not payload.poc_output and self.evidence.latest_observation:
                        payload.poc_output = self.evidence.latest_observation
                    if not payload.poc_script and self.evidence.latest_script:
                        payload.poc_script = self.evidence.latest_script
                    if payload.verification_status == "confirmed" and not (
                        payload.poc_script or payload.reproduction_steps
                    ):
                        return ToolExecutionResult.failure(
                            "missing_poc_evidence",
                            "For confirmed tier_a_poc, supply poc_script and/or reproduction_steps.",
                        )
                else:
                    return ToolExecutionResult.failure(
                        "unsupported_tier", "Use the tier supported by observed evidence."
                    )
                if payload.verification_status == "confirmed" and not (
                    payload.remediation_guide and payload.fix_diff
                ):
                    return ToolExecutionResult.failure(
                        "missing_fix", "Supply remediation_guide and fix_diff."
                    )
            result = await super().execute(args)
            if not result.is_error:
                self.remaining.remove(payload.finding_id)
                result.terminal = not self.remaining
            return result
        return await super().execute(args)


class _HunterSubmissionTool(BaseAuditTool):
    read_only = False
    artifact_type: Literal["candidate_finding", "slice_complete"]

    def __init__(self, submission: _AssignedSubmission):
        self.submission = submission
        self.timeout_seconds = submission.timeout_seconds

    async def execute(self, args: FindingInput | SliceComplete) -> ToolExecutionResult:
        return await self.submission.execute(
            HunterSubmission(artifact_type=self.artifact_type, payload=args)
        )


class _SubmitCandidateFinding(_HunterSubmissionTool):
    name = "submit_candidate_finding"
    description = (
        "Record one candidate finding with its ordered source evidence for the assigned slice."
    )
    args_model = FindingInput
    artifact_type = "candidate_finding"


class _CompleteSlice(_HunterSubmissionTool):
    name = "complete_slice"
    description = (
        "Finish the assigned slice with a summary and signal triage. "
        "Use default_triage_status to bulk-triage remaining pending assigned signals."
    )
    args_model = SliceComplete
    artifact_type = "slice_complete"


class _AssignedBlackboard(BlackboardOpsTool):
    def __init__(self, ctx, slice_):
        super().__init__(ctx)
        self.slice = slice_
        self.args_model = {
            "architect": ArchitectBlackboardArgs,
            "hunter": HunterBlackboardArgs,
            "critic": ReadBlackboardArgs,
            "verifier": ReadBlackboardArgs,
        }[ctx.role]
        self.allowed_actions = get_args(self.args_model.model_fields["action"].annotation)
        self.description = (
            "Access the shared audit blackboard. Allowed actions: "
            + ", ".join(self.allowed_actions)
            + "."
        )
        self.read_only = ctx.role in {"critic", "verifier"}

    async def execute(self, args: ReadBlackboardArgs) -> ToolExecutionResult:
        if args.action not in self.allowed_actions:
            return ToolExecutionResult.failure(
                "outside_assignment",
                f"Allowed actions for {self.ctx.role}: {', '.join(self.allowed_actions)}.",
            )
        if args.action == "record_function_summary" and self.slice is None:
            return ToolExecutionResult.failure(
                "outside_assignment", "A function summary requires an assigned slice."
            )
        if args.action == "update_signal_triage" and (
            self.slice is None or not await _can_triage(self.ctx, self.slice, {args.signal_id})
        ):
            return ToolExecutionResult.failure(
                "outside_assignment",
                "Triage assigned signals, signals in your target files, or signals from your custom rules.",
            )
        return await super().execute(args)


def assignment_tools(
    ctx: AuditToolContext,
    slice_: AuditSlice | None,
    finding_ids: list[str],
    allow_sandbox: bool,
    context: ContextManager,
):
    tools = build_tools_for_role(ctx.role, ctx)
    evidence = None
    if ctx.role == "verifier":
        if ctx.sandbox is not None and allow_sandbox:
            evidence = _SandboxEvidence(context)
            tools["sandbox_exec"] = _ObservedSandboxExec(ctx, evidence)
            tools["sandbox_http"] = _ObservedSandboxHttp(ctx, evidence)
        else:
            tools.pop("sandbox_http", None)
            tools.pop("sandbox_exec", None)
    if ctx.sandbox is None:
        tools["code_search"].args_model = _IndexSearch
        tools.pop("ast_search", None)
        tools.pop("run_custom_rule", None)
    tools["blackboard_ops"] = _AssignedBlackboard(ctx, slice_)
    tools["read_artifact"] = _ArtifactReader(ctx, context)
    submission = _AssignedSubmission(ctx, slice_, finding_ids, evidence)
    if ctx.role == "hunter":
        del tools["submit_artifact"]
        tools["submit_candidate_finding"] = _SubmitCandidateFinding(submission)
        tools["complete_slice"] = _CompleteSlice(submission)
    else:
        tools["submit_artifact"] = submission
    return tools.values()
