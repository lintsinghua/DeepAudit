"""Role-specific submissions and deterministic validation before publishing evidence."""

import asyncio
import re
from typing import Any, Literal

from pydantic import ConfigDict, Field, ValidationInfo, field_validator

from ..blackboard import (
    AuditSlice,
    CandidateFinding,
    CustomTaintSpec,
    DefensePrimitive,
    EvidenceStep,
    SastSignal,
)
from ..runtime.tool_protocol import ToolExecutionResult
from ._base import AuditTool, NonEmpty, ToolArgs
from .blackboard import SignalTriage


class ArchitecturePlan(ToolArgs):
    defense_primitives: list[DefensePrimitive]
    taint_spec: CustomTaintSpec
    entry_points: list[NonEmpty]
    slices: list[AuditSlice]
    summary: NonEmpty


class FindingInput(CandidateFinding):
    model_config = ConfigDict(extra="forbid")
    finding_id: NonEmpty
    author_agent_id: str = Field("", description="Assigned from the calling agent.")
    evidence_chain: list[EvidenceStep] = Field(min_length=1)

    @field_validator("evidence_chain")
    @classmethod
    def unique_steps(cls, steps: list[EvidenceStep]) -> list[EvidenceStep]:
        if len({s.step for s in steps}) != len(steps):
            raise ValueError("Each evidence step needs a distinct step number")
        return steps


BulkTriageStatus = Literal["false_positive", "duplicate", "skipped"]


class SliceComplete(ToolArgs):
    slice_id: NonEmpty
    summary: NonEmpty
    triaged_signals: list[SignalTriage] = Field(default_factory=list)
    default_triage_status: BulkTriageStatus | None = Field(
        default=None,
        description=(
            "Optional triage status applied to all remaining pending assigned signals in this "
            "slice that are not explicitly listed in triaged_signals."
        ),
    )


class CriticReview(ToolArgs):
    finding_id: NonEmpty
    verdict: Literal["accepted", "downgraded", "rejected_fp"]
    confidence: float = Field(ge=0, le=1)
    calibrated_severity: NonEmpty | None = None
    duplicate_of_finding_id: str | None = None
    reasoning: NonEmpty
    counter_evidence: list[dict[str, Any]] = Field(default_factory=list)
    attack_preconditions: str | list[str] | None = None


class VerificationRecord(ToolArgs):
    finding_id: NonEmpty
    verification_tier: Literal["tier_a_poc", "tier_b_script", "tier_c_static"]
    verification_status: NonEmpty
    poc_script: str | None = None
    poc_output: str | None = None
    reproduction_steps: list[str] = Field(default_factory=list)
    remediation_guide: str | None = None
    fix_diff: str | None = None

    @field_validator("reproduction_steps", mode="before")
    @classmethod
    def _none_steps_to_empty(cls, value: Any) -> Any:
        return [] if value is None else value


class ArchitectSubmission(ToolArgs):
    artifact_type: Literal["architecture_plan"]
    payload: ArchitecturePlan


class HunterSubmission(ToolArgs):
    artifact_type: Literal["candidate_finding", "slice_complete"]
    payload: FindingInput | SliceComplete

    @field_validator("payload", mode="before")
    @classmethod
    def validate_selected_type(cls, value: Any, info: ValidationInfo) -> Any:
        model = (
            FindingInput if info.data.get("artifact_type") == "candidate_finding" else SliceComplete
        )
        return model.model_validate(value)


class CriticSubmission(ToolArgs):
    artifact_type: Literal["critic_review"]
    payload: CriticReview


class VerifierSubmission(ToolArgs):
    artifact_type: Literal["verification_record"]
    payload: VerificationRecord


Submission = ArchitectSubmission | HunterSubmission | CriticSubmission | VerifierSubmission

_SCHEMAS = {
    "architect": ArchitectSubmission,
    "hunter": HunterSubmission,
    "critic": CriticSubmission,
    "verifier": VerifierSubmission,
}
_SEVERITY_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
# CandidateFinding is also the persisted record. Only these fields originate
# with the hunter. Gate, review, verification and author metadata have other owners.
_CANDIDATE_FIELDS = {
    "finding_id",
    "slice_id",
    "signal_id",
    "title",
    "vulnerability_type",
    "cwe_id",
    "severity",
    "file_path",
    "line_start",
    "line_end",
    "symbol_name",
    "summary",
    "evidence_chain",
    "attack_preconditions",
}


def _submitted(kind: str, data: dict, *, terminal: bool = False) -> ToolExecutionResult:
    identifier = data.get("finding_id") or data.get("slice_id") or ""
    return ToolExecutionResult(
        content=f"Recorded {kind} {identifier}".rstrip() + ".",
        artifact={"artifact_type": kind, **data},
        terminal=terminal,
    )


def authored_custom_signal_ids(snapshot: dict, agent_id: str) -> set[str]:
    return {
        sid
        for note in snapshot.get("custom_rules", ())
        if note.get("author_agent_id") == agent_id
        for sid in (note.get("payload") or {}).get("signal_ids", ())
    }


class SubmitArtifactTool(AuditTool[Submission]):
    name = "submit_artifact"
    description = "Submit a structured artifact for your role. Candidate evidence is checked against the cited source."
    read_only = False

    def __init__(self, ctx):
        super().__init__(ctx)
        self.args_model = _SCHEMAS[ctx.role]

    async def execute(self, args: Submission) -> ToolExecutionResult:
        if not isinstance(args, self.args_model):
            return ToolExecutionResult.failure(
                "role_forbidden", "Choose an artifact allowed for this role."
            )
        payload = args.payload
        if isinstance(payload, FindingInput):
            return await self._candidate(payload)
        async with self.write_lock:
            if isinstance(payload, ArchitecturePlan):
                return await self._plan(payload)
            if isinstance(payload, SliceComplete):
                return await self._complete(payload)
            finding = await self.board.get_finding(payload.finding_id)
            if finding is None:
                return ToolExecutionResult.failure(
                    "finding_not_found",
                    "Unknown finding in this task.",
                    finding_id=payload.finding_id,
                )
            if isinstance(payload, CriticReview):
                if payload.verdict == "rejected_fp" and payload.duplicate_of_finding_id:
                    retained = await self.board.get_finding(payload.duplicate_of_finding_id)
                    if (
                        retained is None
                        or retained.finding_id == finding.finding_id
                        or retained.critic_verdict == "rejected_fp"
                    ):
                        return ToolExecutionResult.failure(
                            "invalid_duplicate_reference",
                            f"Cannot reject as duplicate of '{payload.duplicate_of_finding_id}' because "
                            "that finding does not exist, matches this finding, or is already rejected_fp. "
                            "Evaluate this finding independently.",
                        )
                finding.original_severity = finding.original_severity or finding.severity
                finding.critic_verdict = payload.verdict
                finding.critic_confidence = payload.confidence
                finding.critic_reasoning = payload.reasoning
                finding.counter_evidence = payload.counter_evidence
                if payload.calibrated_severity is not None:
                    finding.severity = payload.calibrated_severity.lower()
                elif payload.verdict == "downgraded":
                    step_down = {
                        "critical": "high",
                        "high": "medium",
                        "medium": "low",
                        "low": "info",
                    }
                    finding.severity = step_down.get(
                        (finding.severity or "medium").lower(), finding.severity
                    )
                if payload.attack_preconditions is not None:
                    finding.attack_preconditions = payload.attack_preconditions
            else:
                if finding.verification_tier != payload.verification_tier:
                    finding.poc_script, finding.poc_output, finding.reproduction_steps = (
                        None,
                        None,
                        [],
                    )
                finding = finding.model_copy(
                    update=payload.model_dump(exclude={"finding_id"}, exclude_unset=True)
                )
            await self.board.add_finding(finding)
            if (
                isinstance(payload, CriticReview)
                and payload.verdict == "rejected_fp"
                and payload.duplicate_of_finding_id
                and payload.calibrated_severity
            ):
                retained = await self.board.get_finding(payload.duplicate_of_finding_id)
                severity = payload.calibrated_severity.strip().lower()
                if (
                    retained
                    and retained.critic_verdict != "rejected_fp"
                    and retained.severity.lower() in _SEVERITY_RANK
                    and _SEVERITY_RANK.get(severity, -1) > _SEVERITY_RANK[retained.severity.lower()]
                ):
                    retained.original_severity = retained.original_severity or retained.severity
                    retained.severity = severity
                    await self.board.add_finding(retained)
        return _submitted(args.artifact_type, payload.model_dump(exclude_unset=True))

    async def _candidate(self, payload: FindingInput) -> ToolExecutionResult:
        if payload.file_path is not None and not self.ctx.includes_file(payload.file_path):
            return ToolExecutionResult.failure(
                "outside_scope", "Choose a primary location in the task's file scope."
            )
        finding = CandidateFinding(
            **payload.model_dump(include=_CANDIDATE_FIELDS), author_agent_id=self.ctx.agent_id
        )
        passed, errors, repairs = await asyncio.to_thread(
            self.ctx.hard_gate.validate_aligned, finding
        )
        if not passed:
            return ToolExecutionResult.failure(
                "hard_gate_failed",
                "Read the cited lines with read_code, correct the listed evidence and resubmit.",
                finding_id=finding.finding_id,
                errors=errors,
            )
        for step in finding.evidence_chain:
            if step.step in repairs:
                step.line_start, step.line_end, step.code_snippet = repairs[step.step]
        async with self.write_lock:
            existing = await self.board.get_finding(finding.finding_id)
            if existing and existing.evidence_chain == finding.evidence_chain:
                # Replaying a validated candidate must preserve a subsequent review.
                downstream = existing.model_dump(
                    exclude=_CANDIDATE_FIELDS
                    | {
                        "hard_gate_passed",
                        "hard_gate_errors",
                        "fingerprint",
                    }
                )
                if existing.critic_verdict is not None:
                    downstream.update(
                        severity=existing.severity,
                        attack_preconditions=existing.attack_preconditions,
                    )
                finding = finding.model_copy(update=downstream)
            try:
                stored = await self.board.add_finding(finding)
            except ValueError as exc:
                return ToolExecutionResult.failure("finding_conflict", str(exc))
            possible_duplicate = await self.board.possible_duplicate_of(stored)
        return _submitted(
            "candidate_finding",
            {
                "finding_id": stored.finding_id,
                "title": stored.title,
                "severity": stored.severity,
                "slice_id": stored.slice_id,
                "hard_gate_passed": stored.hard_gate_passed,
                **({"possible_duplicate_of": possible_duplicate} if possible_duplicate else {}),
            },
        )

    async def _plan(self, plan: ArchitecturePlan) -> ToolExecutionResult:
        snapshot = await self.board.to_snapshot()
        if self.ctx.in_scope_files is not None:
            # Scope provisional assignments before their first durable checkpoint.
            # Located entrypoints use path:line; route names may also be free text.
            def includes_entry(entry):
                location = re.match(r"^(.+?):\d+\b", entry)
                return location is None or self.ctx.includes_file(location[1])

            plan = plan.model_copy(deep=True)
            plan.entry_points = [e for e in plan.entry_points if includes_entry(e)]
            for item in plan.slices:
                item.target_files = [p for p in item.target_files if self.ctx.includes_file(p)]
                item.signal_ids = [key for key in item.signal_ids if key in snapshot["signals"]]
                item.entry_points = [e for e in item.entry_points if includes_entry(e)]
            plan.slices = [s for s in plan.slices if s.target_files or s.signal_ids]
        for item in plan.defense_primitives:
            await self.board.add_defense_primitive(item)
        await self.board.set_taint_spec(plan.taint_spec)
        for entry in plan.entry_points:
            await self.board.add_entry_point(entry)
        for item in plan.slices:
            if prior := snapshot["slices"].get(item.slice_id):
                progress = {
                    k: prior[k]
                    for k in ("status", "assigned_agent_id", "findings_count", "duration_ms")
                }
                item = item.model_copy(update=progress)
            await self.board.add_slice(item)
        return _submitted("architecture_plan", plan.model_dump(), terminal=True)

    async def _complete(self, payload: SliceComplete) -> ToolExecutionResult:
        snapshot = await self.board.to_snapshot()
        prior = snapshot["slices"].get(payload.slice_id)
        if prior is None:
            return ToolExecutionResult.failure(
                "slice_not_found", "Unknown slice in this task.", slice_id=payload.slice_id
            )
        if prior["assigned_agent_id"] not in (None, self.ctx.agent_id):
            return ToolExecutionResult.failure(
                "slice_assignment", "This slice is assigned to another agent."
            )
        try:
            signals = [t.apply(snapshot["signals"]) for t in payload.triaged_signals]
        except ValueError as exc:
            return ToolExecutionResult.failure("invalid_triage", str(exc))
        explicit_ids = {s.signal_id for s in signals}
        if payload.default_triage_status is not None:
            for sid in sorted(set(prior.get("signal_ids") or ()) - explicit_ids):
                raw_sig = snapshot["signals"].get(sid)
                if raw_sig and raw_sig.get("triage_status", "pending") == "pending":
                    signals.append(
                        SastSignal.model_validate(
                            {
                                **raw_sig,
                                "triage_status": payload.default_triage_status,
                                "triage_notes": "Bulk-triaged with slice completion.",
                            }
                        )
                    )
                    explicit_ids.add(sid)
        slice_findings = [
            f for f in snapshot["findings"].values() if f["slice_id"] == payload.slice_id
        ]
        count = len(slice_findings)
        finding_files = {f["file_path"] for f in slice_findings}
        target_files = set(prior.get("target_files") or ())
        for sid in sorted(authored_custom_signal_ids(snapshot, self.ctx.agent_id) - explicit_ids):
            raw_sig = snapshot["signals"].get(sid)
            if (
                raw_sig
                and raw_sig.get("triage_status", "pending") == "pending"
                and raw_sig.get("file_path") in target_files
            ):
                signals.append(
                    SastSignal.model_validate(
                        {
                            **raw_sig,
                            "triage_status": (
                                "confirmed"
                                if raw_sig.get("file_path") in finding_files
                                else "false_positive"
                            ),
                            "triage_notes": "Auto-triaged with slice completion.",
                        }
                    )
                )
        completed = AuditSlice.model_validate(
            {
                **prior,
                "status": "completed",
                "assigned_agent_id": self.ctx.agent_id,
                "findings_count": count,
            }
        )
        for signal in signals:
            await self.board.add_signal(signal)
        await self.board.add_slice(completed)
        return _submitted(
            "slice_complete", {**payload.model_dump(), "findings_count": count}, terminal=True
        )
