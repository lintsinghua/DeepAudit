"""Deterministic work allocation over the complete Layer A index and scanner inventory."""

from collections import defaultdict
from collections.abc import Collection, Iterable
from itertools import islice
from pathlib import PurePosixPath
from sys import maxsize
from uuid import NAMESPACE_URL, uuid5

from ..blackboard import AuditSlice, SastSignal
from ..intelligence import CodeIndex
from ..intelligence._detection import TEST_PATH
from ..intelligence.search import workspace_path

SLICE_CAPS = {"quick": 4, "standard": 12, "deep": 30}
FILES_PER_SLICE = 15
_FAMILIES = {
    "sql": "sql",
    "exec": "exec",
    "deser": "deser",
    "file": "file",
    "upload": "file",
    "ssrf": "ssrf",
    "network": "ssrf",
    "auth": "auth",
    "memory": "memory",
    "parser": "parser",
}


def _chunks(items):
    rows = iter(items)
    while chunk := list(islice(rows, FILES_PER_SLICE)):
        yield chunk


def _key(*parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, "\0".join(("deepaudit/slice", *parts))))


def _module(path: str) -> str:
    return str(PurePosixPath(path).parent)


class RiskWeightedSlicer:
    def __init__(self, audit_profile: str = "standard"):
        self.cap = SLICE_CAPS[audit_profile]

    def plan(
        self,
        index: CodeIndex,
        signals: Iterable[SastSignal],
        proposed: Iterable[AuditSlice] = (),
        *,
        p0_signals: Collection[str] = (),
    ) -> list[AuditSlice]:
        repo = index.get_repo_map(max_depth=0, top_risk_limit=maxsize)
        risk = {f.file_path: f for f in repo.high_risk_files if not f.is_test}
        by_file = defaultdict(list)
        signal_groups = defaultdict(lambda: defaultdict(list))
        priority = {}
        severity = defaultdict(int)
        for signal in signals:
            path = signal.file_path
            by_file[path].append(signal.signal_id)
            signal_groups[_module(path), signal.cwe_id or signal.rule_id][path].append(
                signal.signal_id
            )
            severity[path] = max(
                severity[path],
                {"critical": 4, "high": 3, "medium": 2, "low": 1}.get(signal.severity.lower(), 0),
            )
            if signal.signal_id in p0_signals or signal.severity.lower() in {"critical", "high"}:
                priority[signal.signal_id] = "P0"
            else:
                priority[signal.signal_id] = "P1" if signal.severity.lower() == "medium" else "P2"

        entries = defaultdict(list)
        entry_groups = defaultdict(set)
        for symbol in index.list_entrypoints(limit=repo.total_symbols):
            if not TEST_PATH.search(symbol.file_path):
                entries[symbol.file_path].append(
                    f"{symbol.file_path}:{symbol.line_start} {symbol.qualified_name}"
                )
                entry_groups[_module(symbol.file_path)].add(symbol.file_path)

        candidates = []

        def add(kind, title, files, rank, *, slice_id=None, hints=()):
            for n, chunk in enumerate(_chunks(files)):
                candidates.append(
                    AuditSlice(
                        slice_id=slice_id if slice_id and n == 0 else _key(kind, title, *chunk),
                        slice_type=kind,
                        title=title,
                        priority=rank,
                        target_files=chunk,
                        entry_points=sorted(
                            {*hints, *(e for path in chunk for e in entries[path])}
                        ),
                    )
                )

        # Preserve concrete architect assignments and rederive all scheduling state locally.
        known_signals = {s: path for path, ids in by_file.items() for s in ids}
        proposals = sorted(proposed, key=lambda s: (s.priority, s.slice_id))
        for item in proposals:
            files = {known_signals[s] for s in item.signal_ids if s in known_signals}
            for raw in item.target_files:
                try:
                    path = workspace_path(raw)
                except ValueError:
                    continue
                source = index.repo_root / path
                if not TEST_PATH.search(path) and source.is_file() and source.resolve() == source:
                    files.add(path)
            add(
                item.slice_type,
                item.title,
                sorted(files),
                item.priority,
                slice_id=item.slice_id,
                hints=item.entry_points,
            )

        for (directory, family), members in sorted(signal_groups.items()):
            ranks = {p: min(priority[s] for s in ids) for p, ids in members.items()}
            for chunk in _chunks(sorted(members, key=lambda p: (ranks[p], -severity[p], p))):
                add("sast_cluster", f"{family} in {directory}", chunk, min(ranks[p] for p in chunk))
        for directory, paths in sorted(entry_groups.items()):
            for chunk in _chunks(sorted(paths)):
                high = any(p in risk and risk[p].risk_score >= 0.48 for p in chunk)
                add(
                    "entrypoint_module",
                    f"Entrypoints in {directory}",
                    chunk,
                    "P0" if high else "P1",
                )
        sinks = defaultdict(list)
        for path, record in risk.items():
            family = next((_FAMILIES[tag] for tag in _FAMILIES if tag in record.risk_tags), None)
            if family and path not in entries and path not in by_file:
                sinks[_module(path), family].append(path)
        for (directory, family), paths in sorted(sinks.items()):
            for chunk in _chunks(sorted(paths, key=lambda p: (-risk[p].risk_score, p))):
                high = any(risk[p].risk_score >= 0.24 for p in chunk)
                add("sink_family", f"{family} in {directory}", chunk, "P1" if high else "P2")

        # Each primary file goes to its highest-priority assignment. All signals and entrypoints
        # for that file travel with it, including overlapping scanner families.
        owners: dict[str, AuditSlice] = {}
        result: list[AuditSlice] = []
        used_ids = set()

        def order(item):
            return (
                item.priority,
                -max(severity[p] for p in item.target_files),
                -max((risk[p].risk_score for p in item.target_files if p in risk), default=0),
            )

        for item in sorted(candidates, key=order):
            new = [p for p in item.target_files if p not in owners]
            if not new:
                if item.entry_points:
                    owner = owners[item.target_files[0]]
                    owner.entry_points = sorted(set(owner.entry_points).union(item.entry_points))
                continue
            if repo.total_files <= 3 and result:
                target = result[0]
            else:
                key = item.slice_id
                while key in used_ids:
                    key = _key(key, *new)
                used_ids.add(key)
                target = item.model_copy(
                    update={
                        "slice_id": key,
                        "target_files": [],
                        "signal_ids": [],
                        "entry_points": [],
                    }
                )
                result.append(target)
            target.target_files.extend(new)
            target.signal_ids.extend(sorted(s for p in new for s in by_file[p]))
            target.entry_points = sorted(set(target.entry_points).union(item.entry_points))
            owners.update(dict.fromkeys(new, target))
        for item in result[self.cap :]:
            item.status = "skipped_budget"
        return result

    def variants(
        self,
        snapshot: dict,
        initial: list[AuditSlice],
    ) -> list[tuple[str, AuditSlice]]:
        """Attribute new matches to their discovering hunter and account for both budgets."""
        covered = {path for item in initial for path in item.target_files}
        available = min(2, self.cap - sum(item.status != "skipped_budget" for item in initial))
        matches = defaultdict(set)
        signals_by_file = defaultdict(set)
        for note in snapshot["custom_rules"]:
            payload = note["payload"]
            for key in payload["signal_ids"]:
                signal = snapshot["signals"][key]
                path = signal["file_path"]
                if path not in covered and not TEST_PATH.search(path):
                    matches[note["author_agent_id"], payload["rule_name"]].add(path)
                    signals_by_file[path].add(key)
        result = []
        for (author, rule), files in sorted(matches.items()):
            for chunk in _chunks(sorted(set(files) - covered)):
                result.append(
                    (
                        author,
                        AuditSlice(
                            slice_id=_key("variant", author, rule, *chunk),
                            slice_type="variant_expansion",
                            title=f"Variants of {rule}",
                            priority="P1",
                            target_files=chunk,
                            signal_ids=sorted(s for p in chunk for s in signals_by_file[p]),
                            status="pending" if len(result) < available else "skipped_budget",
                        ),
                    )
                )
                covered.update(chunk)
        return result
