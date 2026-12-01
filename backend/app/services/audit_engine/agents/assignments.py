"""Bind the existing role tools to one slice or one independent review assignment."""

import json
import re
from pathlib import PurePosixPath
from typing import Literal, get_args

from pydantic import Field

from ..blackboard import AuditSlice
from ..intelligence._detection import TEST_PATH
from ..intelligence.search import workspace_path
from ..runtime import ContextManager, ToolExecutionResult
from ..runtime.context import ArtifactPage
from ..runtime.tool_protocol import BaseAuditTool
from ..tools import AuditToolContext, build_tools_for_role
from ..tools._base import NonEmpty, ToolArgs
from ..tools.blackboard import (
    ArchitectBlackboardArgs, BlackboardOpsTool, HunterBlackboardArgs,
    ReadArtifactArgs, ReadArtifactTool, ReadBlackboardArgs,
)
from ..tools.sandbox import SandboxExecArgs, SandboxExecTool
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
        "", description="Specific remediation guidance (required when verification_status is confirmed)."
    )
    fix_diff: str = Field(
        "", description="Minimal unified fix diff against the cited source (required when verification_status is confirmed)."
    )


class _SandboxVerificationPayload(ToolArgs):
    finding_id: NonEmpty
    verification_tier: Literal["tier_b_script", "tier_c_static"]
    verification_status: Literal["confirmed", "inconclusive"]
    remediation_guide: str = Field(
        "", description="Specific remediation guidance (required when verification_status is confirmed)."
    )
    fix_diff: str = Field(
        "", description="Minimal unified fix diff against the cited source (required when verification_status is confirmed)."
    )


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


class _TestSelection(ToolArgs):
    test_path: NonEmpty


class _RegressionTest(SandboxExecTool):
    description = (
        "Run an existing Python or Node defensive regression test file in the task sandbox."
    )
    args_model = _TestSelection

    def __init__(self, ctx):
        super().__init__(ctx)
        self.observation: str | None = None

    async def execute(self, args: _TestSelection) -> ToolExecutionResult:
        self.observation = None
        path = workspace_path(args.test_path)
        target = self.ctx.project_root / path
        suffix = PurePosixPath(path).suffix
        if not TEST_PATH.search(path) or target.resolve() != target or not target.is_file():
            return ToolExecutionResult.failure(
                "invalid_test", "Select an existing repository test file."
            )
        if suffix == ".py":
            command = ["python3", "-m", "pytest", "-q", "--tb=short", "--"]
            ran = r"\b[1-9]\d* (?:passed|failed)\b"
        elif suffix in {".js", ".cjs", ".mjs"}:
            command = ["node", "--test"]
            ran = r"(?m)^(?:[#ℹ]\s+)?(?:pass|fail) [1-9]\d*\s*$"
        else:
            return ToolExecutionResult.failure(
                "unsupported_test", "Use static review for this toolchain."
            )
        result = await super().execute(
            SandboxExecArgs(
                command=[*command, f"/workspace/{path}"],
                workdir="/workspace",
            )
        )
        if not result.is_error:
            record = json.loads(result.content)
            if (
                record.get("exit_code") in (0, 1)
                and not record.get("timed_out")
                and not record.get("truncated")
                and re.search(ran, record["stdout"])
            ):
                self.observation = f"{path}\n{result.content}"
        return result


async def _can_triage(ctx: AuditToolContext, slice_: AuditSlice, signal_ids: set[str]) -> bool:
    extra = signal_ids.difference(slice_.signal_ids)
    if not extra:
        return True
    snapshot = await ctx.blackboard.to_snapshot()
    target_files = set(slice_.target_files)
    return all(snapshot["signals"].get(sid, {}).get("file_path") in target_files
               for sid in extra - authored_custom_signal_ids(snapshot, ctx.agent_id))


class _AssignedSubmission(SubmitArtifactTool):
    def __init__(self, ctx, slice_, finding_ids, regression):
        super().__init__(ctx)
        self.slice = slice_
        self.remaining = set(finding_ids)
        self.regression = regression
        if ctx.role == "verifier":
            self.args_model = (
                _SandboxVerifierSubmission if regression is not None else _StaticVerifierSubmission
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
            # Convert exact role schema into canonical VerifierSubmission for parent persistence
            args = VerifierSubmission(
                artifact_type="verification_record",
                payload=VerificationRecord(
                    finding_id=args.payload.finding_id,
                    verification_tier=args.payload.verification_tier,
                    verification_status=args.payload.verification_status,
                    remediation_guide=args.payload.remediation_guide or None,
                    fix_diff=args.payload.fix_diff or None,
                ),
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
            elif not await _can_triage(self.ctx, self.slice, {t.signal_id for t in payload.triaged_signals}):
                return ToolExecutionResult.failure(
                    "wrong_signal", "Triage assigned signals, signals in your target files, or signals from your custom rules."
                )
        if isinstance(payload, (CriticReview, VerificationRecord)):
            if payload.finding_id not in self.remaining:
                return ToolExecutionResult.failure(
                    "wrong_finding", "Choose an outstanding assigned finding."
                )
            if isinstance(payload, VerificationRecord):
                if payload.poc_script or payload.reproduction_steps or payload.poc_output:
                    return ToolExecutionResult.failure(
                        "invalid_evidence",
                        "Omit poc_script, poc_output, and reproduction_steps; pass only finding_id, verification_tier, verification_status, remediation_guide, and fix_diff.",
                    )
                if (
                    payload.verification_tier == "tier_b_script"
                    and self.regression
                    and self.regression.observation
                ):
                    payload.poc_output = self.regression.observation
                elif payload.verification_tier != "tier_c_static":
                    return ToolExecutionResult.failure(
                        "unsupported_tier", "Use the tier supported by observed evidence."
                    )
                if payload.verification_status not in {"confirmed", "inconclusive"}:
                    return ToolExecutionResult.failure(
                        "invalid_status", "Choose confirmed or inconclusive."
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
        return await self.submission.execute(HunterSubmission(artifact_type=self.artifact_type, payload=args))


class _SubmitCandidateFinding(_HunterSubmissionTool):
    name = "submit_candidate_finding"
    description = "Record one candidate finding with its ordered source evidence for the assigned slice."
    args_model = FindingInput
    artifact_type = "candidate_finding"


class _CompleteSlice(_HunterSubmissionTool):
    name = "complete_slice"
    description = "Finish the assigned slice with a summary and signal triage."
    args_model = SliceComplete
    artifact_type = "slice_complete"


class _AssignedBlackboard(BlackboardOpsTool):
    def __init__(self, ctx, slice_):
        super().__init__(ctx)
        self.slice = slice_
        self.args_model = {
            "architect": ArchitectBlackboardArgs, "hunter": HunterBlackboardArgs,
            "critic": ReadBlackboardArgs, "verifier": ReadBlackboardArgs,
        }[ctx.role]
        self.allowed_actions = get_args(self.args_model.model_fields["action"].annotation)
        self.description = "Access the shared audit blackboard. Allowed actions: " + ", ".join(self.allowed_actions) + "."
        self.read_only = ctx.role in {"critic", "verifier"}

    async def execute(self, args: ReadBlackboardArgs) -> ToolExecutionResult:
        if args.action not in self.allowed_actions:
            return ToolExecutionResult.failure(
                "outside_assignment", f"Allowed actions for {self.ctx.role}: {', '.join(self.allowed_actions)}."
            )
        if args.action == "record_function_summary" and self.slice is None:
            return ToolExecutionResult.failure("outside_assignment", "A function summary requires an assigned slice.")
        if args.action == "update_signal_triage" and (
            self.slice is None or not await _can_triage(self.ctx, self.slice, {args.signal_id})
        ):
            return ToolExecutionResult.failure(
                "outside_assignment", "Triage assigned signals, signals in your target files, or signals from your custom rules."
            )
        return await super().execute(args)


def assignment_tools(
    ctx: AuditToolContext,
    slice_: AuditSlice | None,
    finding_ids: list[str],
    allow_tests: bool,
    context: ContextManager,
):
    tools = build_tools_for_role(ctx.role, ctx)
    regression = None
    if ctx.role == "verifier":
        tools.pop("sandbox_http")
        tools.pop("sandbox_exec")
        if ctx.sandbox is not None and allow_tests:
            regression = tools["sandbox_exec"] = _RegressionTest(ctx)
    if ctx.sandbox is None:
        tools["code_search"].args_model = _IndexSearch
        tools.pop("ast_search", None)
        tools.pop("run_custom_rule", None)
    tools["blackboard_ops"] = _AssignedBlackboard(ctx, slice_)
    tools["read_artifact"] = _ArtifactReader(ctx, context)
    submission = _AssignedSubmission(ctx, slice_, finding_ids, regression)
    if ctx.role == "hunter":
        del tools["submit_artifact"]
        tools["submit_candidate_finding"] = _SubmitCandidateFinding(submission)
        tools["complete_slice"] = _CompleteSlice(submission)
    else:
        tools["submit_artifact"] = submission
    return tools.values()
