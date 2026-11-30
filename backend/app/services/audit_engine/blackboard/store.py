import asyncio
import hashlib
import json
import os
import posixpath
import re
import tempfile
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .artifacts import ArtifactStore
from .models import (
    AuditSlice,
    CandidateFinding,
    CustomTaintSpec,
    DefensePrimitive,
    FunctionSummary,
    SastSignal,
)


class _Snapshot(BaseModel):
    version: Literal[1] = 1
    task_id: str
    defense_primitives: dict[str, DefensePrimitive] = Field(default_factory=dict)
    taint_spec: CustomTaintSpec = Field(default_factory=CustomTaintSpec)
    entry_points: list[str] = Field(default_factory=list)
    function_summaries: dict[str, FunctionSummary] = Field(default_factory=dict)
    slices: dict[str, AuditSlice] = Field(default_factory=dict)
    signals: dict[str, SastSignal] = Field(default_factory=dict)
    findings: dict[str, CandidateFinding] = Field(default_factory=dict)
    custom_rules: list[dict[str, Any]] = Field(default_factory=list)


_RECORD_MAPS = {"defense_primitives", "function_summaries", "signals", "slices", "findings"}


def blackboard_delta(previous: dict, current: dict) -> dict:
    """Agent writes can add or replace records. The planner replaces slices at a full checkpoint."""
    delta = {}
    for key, value in current.items():
        if key in _RECORD_MAPS:
            prior = previous[key]
            changed = {}
            for record_id, record in value.items():
                old = prior.get(record_id)
                if old is None:
                    changed[record_id] = record
                elif record != old:
                    changed[record_id] = {field: v for field, v in record.items() if v != old.get(field)}
            if changed:
                delta[key] = changed
        elif value != previous.get(key):
            delta[key] = value
    return delta


def apply_blackboard_delta(board: dict, delta: dict) -> None:
    for key, value in delta.items():
        if key in _RECORD_MAPS:
            records = board.setdefault(key, {})
            for record_id, fields in value.items():
                records.setdefault(record_id, {}).update(fields)
        else:
            board[key] = value


def _normalized_file(path: str | None) -> str:
    return posixpath.normpath((path or "").strip().replace("\\", "/")).removeprefix("/workspace/")


def _fingerprint(finding: CandidateFinding) -> str:
    kind = re.sub(r"[\W_]+", "_", finding.vulnerability_type.casefold()).strip("_")
    aliases = {
        "sqli": "sql_injection",
        "cross_site_scripting": "xss",
        "directory_traversal": "path_traversal",
        "server_side_request_forgery": "ssrf",
        "insecure_direct_object_reference": "idor",
    }
    kind = aliases.get(kind, kind)
    if kind in {"", "other", "unknown"} and finding.cwe_id:
        kind = finding.cwe_id.strip().casefold()
    symbol = (finding.symbol_name or "").strip()
    # Explicit tags distinguish a numeric symbol from the ten-line fallback bucket.
    anchor = (
        ("symbol", symbol) if symbol else ("lines", (max(finding.line_start or 1, 1) - 1) // 10)
    )
    key = json.dumps((kind, _normalized_file(finding.file_path), anchor), ensure_ascii=False)
    return hashlib.sha256(key.encode()).hexdigest()


def _evidence_rank(finding: CandidateFinding) -> tuple:
    chain = finding.evidence_chain
    locations = {(s.role, _normalized_file(s.file_path), s.line_start, s.line_end) for s in chain}
    return (
        len(locations),
        finding.hard_gate_passed,
        sum(bool(s.symbol) for s in chain),
        sum(len(s.code_snippet.strip()) + len(s.explanation.strip()) for s in chain),
    )


def _write_snapshot(path: Path, snapshot: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(snapshot, file, ensure_ascii=False)
            file.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


class AuditBlackboard:
    def __init__(self, task_id: str, task_dir: Path):
        self._state = _Snapshot(task_id=task_id)
        self._fingerprints: dict[str, str] = {}
        self._lock = asyncio.Lock()
        self.artifacts = ArtifactStore(task_dir)

    async def add_defense_primitive(self, primitive: DefensePrimitive) -> None:
        async with self._lock:
            self._state.defense_primitives[primitive.id] = primitive.model_copy(deep=True)

    async def set_taint_spec(self, spec: CustomTaintSpec) -> None:
        async with self._lock:
            self._state.taint_spec = spec.model_copy(deep=True)

    async def add_entry_point(self, entry: str) -> None:
        async with self._lock:
            if entry not in self._state.entry_points:
                self._state.entry_points.append(entry)

    async def put_function_summary(self, summary: FunctionSummary) -> None:
        async with self._lock:
            self._state.function_summaries[summary.symbol_key] = summary.model_copy(deep=True)

    async def get_function_summary(self, symbol_key: str) -> FunctionSummary | None:
        async with self._lock:
            summary = self._state.function_summaries.get(symbol_key)
            return summary.model_copy(deep=True) if summary else None

    async def add_slice(self, slice_: AuditSlice) -> None:
        async with self._lock:
            self._state.slices[slice_.slice_id] = slice_.model_copy(deep=True)

    async def add_signal(self, signal: SastSignal) -> None:
        async with self._lock:
            self._state.signals[signal.signal_id] = signal.model_copy(deep=True)

    async def add_finding(self, finding: CandidateFinding) -> CandidateFinding:
        """Return the stable finding ID and the richest intact chain for this root cause."""
        async with self._lock:
            fingerprint = _fingerprint(finding)
            findings = self._state.findings
            if (
                finding.finding_id in findings
                and findings[finding.finding_id].fingerprint != fingerprint
            ):
                raise ValueError("Finding ID already belongs to another root cause")
            stable_id = self._fingerprints.get(fingerprint, finding.finding_id)
            existing = findings.get(stable_id)
            updating_verdict = (
                existing is not None
                and finding.finding_id == stable_id
                and finding.evidence_chain == existing.evidence_chain
            )
            if (
                existing is None
                or updating_verdict
                or _evidence_rank(finding) > _evidence_rank(existing)
            ):
                # A chain and its gate/critic results travel together. Concatenating
                # independent paths could manufacture a data-flow edge.
                existing = finding.model_copy(deep=True)
                existing.finding_id, existing.fingerprint = stable_id, fingerprint
                findings[stable_id] = existing
                self._fingerprints[fingerprint] = stable_id
            return existing.model_copy(deep=True)

    async def add_custom_rule(self, note: dict[str, Any]) -> None:
        async with self._lock:
            self._state.custom_rules.append(dict(note))

    async def get_finding(self, finding_id: str) -> CandidateFinding | None:
        async with self._lock:
            finding = self._state.findings.get(finding_id)
            return finding.model_copy(deep=True) if finding else None

    async def possible_duplicate_of(self, finding: CandidateFinding) -> str | None:
        cwe = (finding.cwe_id or "").strip().casefold()
        if not cwe or not finding.file_path:
            return None
        path = _normalized_file(finding.file_path)
        async with self._lock:
            for other in self._state.findings.values():
                if (other.finding_id != finding.finding_id and other.critic_verdict != "rejected_fp"
                        and (other.cwe_id or "").strip().casefold() == cwe
                        and _normalized_file(other.file_path) == path
                        and abs((other.line_start or 0) - (finding.line_start or 0)) <= 40):
                    return other.finding_id
        return None

    async def to_snapshot(self, path: Path | None = None) -> dict[str, Any]:
        async with self._lock:
            snapshot = self._state.model_dump(mode="json")
            if path is not None:
                # Serialize same-board writers through the atomic replacement, even on cancellation.
                job = asyncio.create_task(asyncio.to_thread(_write_snapshot, Path(path), snapshot))
                try:
                    await asyncio.shield(job)
                finally:
                    await job
            return snapshot

    @classmethod
    async def from_snapshot(
        cls, snapshot: dict[str, Any] | str | Path, task_dir: Path
    ) -> "AuditBlackboard":
        if isinstance(snapshot, (str, Path)):
            data = await asyncio.to_thread(Path(snapshot).read_bytes)
            state = _Snapshot.model_validate_json(data)
        else:
            state = _Snapshot.model_validate(snapshot).model_copy(deep=True)
        board = cls(state.task_id, task_dir)
        for key, finding in state.findings.items():
            fingerprint = _fingerprint(finding)
            if key != finding.finding_id or fingerprint in board._fingerprints:
                raise ValueError(
                    "Snapshot contains inconsistent finding IDs or duplicate root causes"
                )
            finding.fingerprint = fingerprint
            board._fingerprints[fingerprint] = key
        board._state = state
        return board

    async def render_prompt_digest(
        self,
        max_chars: int = 4000,
        *,
        relevant_files: Collection[str] | None = None,
    ) -> str:
        if max_chars < 0:
            raise ValueError("Expected a nonnegative character budget")
        files = (
            None if relevant_files is None else {_normalized_file(path) for path in relevant_files}
        )
        async with self._lock:
            state = self._state
            defenses = (
                f"{d.name} [{d.category}] {d.file_path}:{d.line_start} ({d.scope}) {d.description}"
                for d in state.defense_primitives.values()
            )
            taint = (
                f"{name} {json.dumps(value, ensure_ascii=False)}"
                for name, value in state.taint_spec
                if value
            )
            summaries = (
                f"{s.symbol_key} {s.signature} ({s.file_path}) {s.taint_propagation}, "
                f"sanitizes={s.sanitizes}, sinks={s.sinks_reached}, auth={s.auth_checks}"
                for s in state.function_summaries.values()
                if files is None or _normalized_file(s.file_path) in files
            )
            sections = [
                ("Defenses", defenses),
                ("Custom taint spec", taint),
                ("Entry points", state.entry_points),
                ("Function summaries", summaries),
            ]
            candidates = sorted(
                (f for f in state.findings.values() if f.critic_verdict != "rejected_fp"),
                key=lambda f: (files is not None and _normalized_file(f.file_path) not in files, f.finding_id),
            )
            if candidates:
                sections.append(("Submitted candidates", (
                    f"{f.finding_id} [{f.severity}] {f.cwe_id or f.vulnerability_type} "
                    f"{f.file_path}:{f.line_start} {f.title[:90]}" for f in candidates
                )))
            result = ""
            for i, (title, entries) in enumerate(sections):
                # Reserve space for each remaining section, even after a very large first entry.
                budget = (max_chars - len(result)) // (len(sections) - i)
                result += _digest_section(title, entries, budget)
            return result.rstrip()


def _digest_section(title: str, entries: Iterable[str], budget: int) -> str:
    text = f"{title}\n"
    for entry in entries:
        if len(text) >= budget:
            break
        text += f"  {entry[:budget]}\n"
    if len(text) > budget:
        return (text[: max(0, budget - 2)] + "…\n")[:budget]
    return text
