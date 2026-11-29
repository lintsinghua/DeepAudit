"""Suite manifests, engine predictions, and the JSON scorecard format."""

from datetime import datetime
from typing import Any, Literal, Self

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


class ExpectedFinding(BaseModel):
    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)

    id: str = Field(min_length=1)
    vulnerability_type: str | None = None
    cwe_id: str | None = None
    severity: str | None = None
    file_path: str = Field(min_length=1)
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    symbol_name: str | None = None
    description: str = ""
    call_chain_files: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_label(self) -> Self:
        if not (self.vulnerability_type or self.cwe_id):
            raise ValueError("An expected finding needs a vulnerability type or CWE")
        if self.line_start and self.line_end and self.line_end < self.line_start:
            raise ValueError("line_end precedes line_start")
        return self


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    name: str
    language: str
    source_benchmark: str
    repo_path: str = Field(min_length=1)
    is_negative_control: bool = False
    is_patched_pair: bool = False
    pair_id: str | None = None
    expected_findings: list[ExpectedFinding]
    forbidden_cwe_or_types: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_findings(self) -> Self:
        ids = [finding.id for finding in self.expected_findings]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Duplicate expected finding ID in {self.case_id}")
        return self

    @property
    def patched_fp_eligible(self) -> bool:
        return self.is_negative_control or (self.is_patched_pair and not self.expected_findings)


class SuiteManifest(BaseModel):
    suite_name: str
    description: str = ""
    cases: list[EvalCase] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_cases(self) -> Self:
        ids = [case.case_id for case in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate case_id in manifest")
        return self


class ActualFinding(BaseModel):
    """Unlocated and unclassified predictions still count as predictions."""

    model_config = ConfigDict(coerce_numbers_to_str=True)

    title: str = ""
    vulnerability_type: str | None = Field(
        default=None, validation_alias=AliasChoices("vulnerability_type", "vuln_type", "type")
    )
    cwe_id: str | None = Field(default=None, validation_alias=AliasChoices("cwe_id", "cwe"))
    severity: str | None = None
    file_path: str | None = Field(
        default=None, validation_alias=AliasChoices("file_path", "file", "location")
    )
    line_start: int | None = Field(
        default=None, validation_alias=AliasChoices("line_start", "line")
    )
    line_end: int | None = None
    symbol_name: str | None = None
    is_verified: bool = False
    verification_tier: str | None = None
    critic_verdict: str | None = None
    evidence_chain: list[dict[str, Any]] = Field(default_factory=list)
    # v1 has no HardGate. An absent observation is distinct from a failed gate.
    hard_gate_passed: bool | None = None


class MatchedPair(BaseModel):
    expected_id: str
    actual_index: int
    actual: ActualFinding
    file_match: bool  # True only for the labeled file, including when also in the chain.


class Usage(BaseModel):
    tokens_prompt: int = 0
    tokens_completion: int = 0
    tokens_cached: int = 0
    tokens_total: int = 0
    cost_usd: float | None = None


class RunConfig(BaseModel):
    """Only the benchmark worker receives these settings. Keys stay in the environment."""

    base_url: str = Field(default="https://openrouter.ai/api/v1", min_length=1)
    model: str = Field(default="deepseek/deepseek-v4.1-flash-1017", min_length=1)
    reasoning_effort: str = Field(default="max", min_length=1)
    api_key_env: str = Field(default="OPENROUTER_API_KEY", min_length=1)
    timeout: float = Field(default=240, gt=0, allow_inf_nan=False)
    skip_rag: bool = True


class CaseMetrics(Usage):
    case_id: str
    engine: str
    tp: int = 0
    fp: int = 0
    fn: int = 0
    patched_fp: int = 0
    patched_fp_eligible: bool = False
    precision: float = 0
    recall: float = 0
    f1: float = 0
    file_localization_hits: int = 0
    chain_valid_count: int = 0
    hard_gate_evaluated_count: int = 0
    critic_rejected_count: int = 0
    critic_reviewed_count: int = 0
    critic_intercepted_fp: int = 0
    duration_seconds: float = 0
    status: Literal["ok", "error", "timeout", "not_implemented"] = "ok"
    error: str | None = None
    matched_pairs: list[MatchedPair] = Field(default_factory=list)
    unmatched_actual: list[ActualFinding] = Field(default_factory=list)
    missed_expected: list[ExpectedFinding] = Field(default_factory=list)


class SuiteReport(BaseModel):
    run_id: str
    engine: str
    model: str
    reasoning_effort: str
    suite_name: str
    timestamp: datetime
    cases: list[CaseMetrics]
    summary: dict[str, Any]
