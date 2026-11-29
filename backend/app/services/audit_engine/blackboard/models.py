from typing import Any, Literal

from pydantic import BaseModel, Field


class EvidenceStep(BaseModel):
    step: int
    role: Literal["source", "propagator", "sanitizer_bypass", "sink"]
    file_path: str
    line_start: int
    line_end: int
    symbol: str | None = None
    code_snippet: str
    explanation: str


class DefensePrimitive(BaseModel):
    id: str
    name: str
    category: Literal[
        "auth",
        "authz",
        "validation",
        "sanitization",
        "orm",
        "template_escape",
        "csrf_cors",
        "other",
    ]
    file_path: str
    line_start: int
    scope: str
    description: str
    confidence: float = Field(ge=0, le=1)


class CustomTaintSpec(BaseModel):
    sources: list[dict[str, Any]] = Field(default_factory=list)
    sinks: list[dict[str, Any]] = Field(default_factory=list)
    sanitizers: list[dict[str, Any]] = Field(default_factory=list)
    notes: str = ""


class FunctionSummary(BaseModel):
    symbol_key: str
    file_path: str
    signature: str
    taint_propagation: str
    sanitizes: list[str] = Field(default_factory=list)
    sinks_reached: list[str] = Field(default_factory=list)
    auth_checks: list[str] = Field(default_factory=list)
    author_agent_id: str


class AuditSlice(BaseModel):
    slice_id: str
    slice_type: Literal["sast_cluster", "entrypoint_module", "sink_family", "variant_expansion"]
    title: str
    priority: Literal["P0", "P1", "P2"]
    target_files: list[str] = Field(default_factory=list)
    entry_points: list[str] = Field(default_factory=list)
    signal_ids: list[str] = Field(default_factory=list)
    status: Literal["pending", "running", "completed", "skipped_budget", "failed"] = "pending"
    assigned_agent_id: str | None = None
    findings_count: int = Field(default=0, ge=0)
    duration_ms: int = Field(default=0, ge=0)


class SastSignal(BaseModel):
    signal_id: str
    tool_name: str
    rule_id: str
    cwe_id: str | None = None
    severity: str
    file_path: str
    line_start: int
    line_end: int
    message: str
    snippet: str = ""
    cluster_key: str
    triage_status: Literal["pending", "confirmed", "false_positive", "duplicate", "skipped"] = (
        "pending"
    )
    linked_finding_id: str | None = None


class CandidateFinding(BaseModel):
    finding_id: str
    slice_id: str | None = None
    signal_id: str | None = None
    author_agent_id: str
    title: str
    vulnerability_type: str
    cwe_id: str | None = None
    severity: str
    original_severity: str | None = None
    file_path: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    symbol_name: str | None = None
    summary: str = ""
    evidence_chain: list[EvidenceStep] = Field(default_factory=list)
    attack_preconditions: str | list[str] = Field(default_factory=list)
    remediation_guide: str | None = None
    fix_diff: str | None = None
    hard_gate_passed: bool = False
    hard_gate_errors: list[str] = Field(default_factory=list)
    critic_verdict: Literal["accepted", "downgraded", "rejected_fp"] | None = None
    critic_confidence: float | None = Field(default=None, ge=0, le=1)
    critic_reasoning: str | None = None
    counter_evidence: list[dict[str, Any]] = Field(default_factory=list)
    verification_tier: Literal[
        "tier_a_poc", "tier_b_script", "tier_c_static", "legacy_verified", "unverified"
    ] = "unverified"
    verification_status: str | None = None
    poc_script: str | None = None
    poc_output: str | None = None
    reproduction_steps: list[str] = Field(default_factory=list)
    fingerprint: str | None = None
