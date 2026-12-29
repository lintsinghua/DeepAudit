"""Deterministic work allocation over the complete Layer A index and scanner inventory."""

import re
from collections import defaultdict, deque
from collections.abc import Collection, Iterable
from pathlib import PurePosixPath
from posixpath import commonpath
from sys import maxsize
from uuid import NAMESPACE_URL, uuid5

from ..blackboard import AuditSlice, SastSignal
from ..intelligence import CodeIndex
from ..intelligence._detection import TEST_PATH
from ..intelligence.search import workspace_path

FILES_PER_SLICE = 10
MAX_SIGNALS_PER_SLICE = 30
MAX_VARIANT_SLICES = 8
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


def _chunks(files, signals_by_file):
    chunk = []
    signal_count = 0
    for path in files:
        count = len(signals_by_file.get(path, ()))
        if chunk and (
            len(chunk) == FILES_PER_SLICE or signal_count + count > MAX_SIGNALS_PER_SLICE
        ):
            yield chunk
            chunk, signal_count = [], 0
        chunk.append(path)
        signal_count += count
    if chunk:
        yield chunk


def _slice_entry_points(
    hints: Iterable[str],
    chunk: Collection[str],
    entries: dict[str, list[str]],
) -> list[str]:
    chunk_set = set(chunk)
    selected = []
    for hint in hints:
        loc = re.match(r"^(.+?):\d+\b", hint)
        if loc is None or loc[1] in chunk_set:
            selected.append(hint)
    return sorted({*selected, *(e for p in chunk for e in entries[p])})


def _key(*parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, "\0".join(("deepaudit/slice", *parts))))


def _module(path: str) -> str:
    return str(PurePosixPath(path).parent)


def _small(item: AuditSlice, max_files: int) -> bool:
    return len(item.target_files) <= max_files and len(item.signal_ids) < 12


def _merge(left: AuditSlice, right: AuditSlice, directory: PurePosixPath) -> AuditSlice:
    files = sorted(left.target_files + right.target_files)
    kind = left.slice_type if left.slice_type == right.slice_type else "entrypoint_module"
    label = {
        "sast_cluster": "SAST review",
        "sink_family": "Related sinks",
        "entrypoint_module": "Module review",
    }[kind]
    return AuditSlice(
        slice_id=_key("coalesced", kind, left.priority, *files),
        slice_type=kind,
        title=f"{label}: {directory}",
        priority=left.priority,
        target_files=files,
        signal_ids=sorted(set(left.signal_ids).union(right.signal_ids)),
        entry_points=sorted(set(left.entry_points).union(right.entry_points)),
    )


def _coalesce(slices: list[AuditSlice], *, mixed: bool = False) -> list[AuditSlice]:
    """Pack siblings first. Only partially filled groups travel up to the next ancestor."""
    by_directory = defaultdict(list)
    directories = set()
    result = []
    max_small_files = 3 if mixed else 5
    for item in slices:
        if mixed and item.priority == "P0":
            result.append(item)
            continue
        directory = PurePosixPath(commonpath([_module(p) for p in item.target_files]))
        by_directory[directory].append(item)
        directories.add(directory)
        directories.update(p for p in directory.parents if p.parts)

    for directory in sorted(directories, key=lambda p: (-len(p.parts), p)):
        groups = defaultdict(dict)
        siblings = sorted(
            by_directory.pop(directory),
            key=lambda s: (_small(s, max_small_files), -len(s.target_files), s.target_files),
        )
        for order, item in enumerate(siblings):
            buckets = groups[item.priority, None if mixed else item.slice_type]
            if _small(item, max_small_files):
                # Only inspect occupied capacities. The oldest compatible head gives
                # exactly the previous first-fit order, even after a merge is requeued.
                fits = (
                    key
                    for key in buckets
                    if key[0] >= len(item.target_files)
                    and key[1] >= len(item.signal_ids)
                    and (not key[2] or item.slice_type == "sast_cluster")
                )
                key = min(fits, key=lambda k: buckets[k][0][0], default=None)
                if key is not None:
                    _, other = buckets[key].popleft()
                    if not buckets[key]:
                        del buckets[key]
                    item = _merge(other, item, directory)
            if (
                len(item.target_files) >= FILES_PER_SLICE
                or len(item.signal_ids) > MAX_SIGNALS_PER_SLICE
            ):
                result.append(item)
            else:
                key = (
                    FILES_PER_SLICE - len(item.target_files),
                    MAX_SIGNALS_PER_SLICE - len(item.signal_ids),
                    mixed and item.slice_type == "sast_cluster" and not _small(item, 5),
                )
                buckets.setdefault(key, deque()).append((order, item))
        # Root-level files have their own group. Never join separate top-level modules.
        destination = by_directory[directory.parent] if len(directory.parts) > 1 else result
        for buckets in groups.values():
            destination.extend(
                item for _, item in sorted(pair for bucket in buckets.values() for pair in bucket)
            )
    return result


class RiskWeightedSlicer:
    def __init__(self, audit_profile: str = "deep", *, max_slices: int | None = None):
        if max_slices is not None and max_slices < 0:
            raise ValueError("max_slices must be non-negative")
        self.cap = max_slices

    def plan(
        self,
        index: CodeIndex,
        signals: Iterable[SastSignal],
        proposed: Iterable[AuditSlice] = (),
        *,
        p0_signals: Collection[str] = (),
        target_files: Collection[str] | None = None,
    ) -> list[AuditSlice]:
        repo = index.get_repo_map(max_depth=0, top_risk_limit=maxsize)
        risk = {f.file_path: f for f in repo.high_risk_files if not f.is_test}
        interpolated_mappers = {
            path for path, record in risk.items() if "mybatis_sql_interpolation" in record.risk_tags
        }
        by_file = defaultdict(set)
        signal_groups = defaultdict(lambda: defaultdict(list))
        priority = {}
        severity = defaultdict(int)
        for signal in signals:
            path = signal.file_path
            by_file[path].add(signal.signal_id)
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
                priority[signal.signal_id] = (
                    "P1"
                    if signal.severity.lower() == "medium" or path in interpolated_mappers
                    else "P2"
                )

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
            if files:
                candidates.append(
                    AuditSlice(
                        slice_id=slice_id or _key(kind, title, *files),
                        slice_type=kind,
                        title=title,
                        priority=rank,
                        target_files=files,
                        entry_points=sorted(set(hints)),
                    )
                )

        # Preserve concrete architect assignments and rederive all scheduling state locally.
        known_signals = {s: path for path, ids in by_file.items() for s in ids}
        proposals = sorted(proposed, key=lambda s: (s.priority, s.slice_id))
        indexed = index.file_paths() if proposals or target_files else set()
        required = indexed.intersection(target_files or ())
        for item in proposals:
            files = {known_signals[s] for s in item.signal_ids if s in known_signals}
            for raw in item.target_files:
                try:
                    path = workspace_path(raw)
                except ValueError:
                    continue
                source = index.repo_root / path
                if (
                    path in indexed
                    and (path in required or not TEST_PATH.search(path))
                    and source.is_file()
                    and source.resolve() == source
                ):
                    files.add(path)
            add(
                item.slice_type,
                item.title,
                sorted(files),
                item.priority,
                slice_id=item.slice_id,
                hints=item.entry_points,
            )
        proposal_count = len(candidates)

        for (directory, family), members in sorted(signal_groups.items()):
            ranks = {p: min(priority[s] for s in ids) for p, ids in members.items()}
            for chunk in _chunks(
                sorted(members, key=lambda p: (ranks[p], -severity[p], p)), by_file
            ):
                add("sast_cluster", f"{family} in {directory}", chunk, min(ranks[p] for p in chunk))
        for directory, paths in sorted(entry_groups.items()):
            for chunk in _chunks(sorted(paths), by_file):
                high = any(p in risk and risk[p].risk_score >= 0.48 for p in chunk)
                add(
                    "entrypoint_module",
                    f"Entrypoints in {directory}",
                    chunk,
                    "P0" if high else "P1",
                )
        if "MyBatis" in repo.frameworks and "java" in repo.languages:
            for mapper, interface in index.mybatis_mapper_interfaces():
                if TEST_PATH.search(mapper) or TEST_PATH.search(interface):
                    continue
                rank = "P1" if mapper in interpolated_mappers else "P2"
                for chunk in _chunks([mapper, interface], by_file):
                    add("sink_family", f"MyBatis mapper {mapper}", chunk, rank)

        sinks = defaultdict(list)
        for path, record in risk.items():
            family = next((_FAMILIES[tag] for tag in _FAMILIES if tag in record.risk_tags), None)
            if family and path not in entries and path not in by_file:
                sinks[_module(path), family].append(path)
        for (directory, family), paths in sorted(sinks.items()):
            for chunk in _chunks(sorted(paths, key=lambda p: (-risk[p].risk_score, p)), by_file):
                high = any(risk[p].risk_score >= 0.24 for p in chunk)
                add("sink_family", f"{family} in {directory}", chunk, "P1" if high else "P2")

        # Explicit file selections also cover files without a known sink or entrypoint.
        if required:
            remaining = defaultdict(list)
            for path in sorted(
                required.difference(p for item in candidates for p in item.target_files)
            ):
                remaining[_module(path)].append(path)
            for directory, paths in remaining.items():
                for chunk in _chunks(paths, by_file):
                    add("entrypoint_module", f"Module review: {directory}", chunk, "P2")

        # Reserve architect assignments first. Overlapping deterministic assignments can
        # raise their priority, and every file brings all its signals and entrypoints.
        owners: dict[str, AuditSlice] = {}
        architect, deterministic = [], []

        def order(item):
            return (
                item.priority,
                -max(severity[p] for p in item.target_files),
                -max((risk[p].risk_score for p in item.target_files if p in risk), default=0),
            )

        candidates[proposal_count:] = sorted(candidates[proposal_count:], key=order)
        for i, item in enumerate(candidates):
            for path in item.target_files:
                if path in owners:
                    owners[path].priority = min(owners[path].priority, item.priority)
            new = [p for p in item.target_files if p not in owners]
            if not new:
                if item.entry_points:
                    owner = owners[item.target_files[0]]
                    owner.entry_points = sorted(set(owner.entry_points).union(item.entry_points))
                continue
            sorted_new = sorted(new)
            if i < proposal_count:
                chunks = list(_chunks(sorted_new, by_file))
                orig_hints = item.entry_points
                orig_title = item.title
                orig_slice_id = item.slice_id
                for idx, chunk in enumerate(chunks, 1):
                    if len(chunks) == 1:
                        part = item
                        part.entry_points = sorted(
                            {*orig_hints, *(e for p in chunk for e in entries[p])}
                        )
                    else:
                        part = (
                            item
                            if idx == 1
                            else item.model_copy(update={"slice_id": _key(orig_slice_id, *chunk)})
                        )
                        part.title = f"{orig_title} (part {idx}/{len(chunks)})"
                        part.entry_points = _slice_entry_points(orig_hints, chunk, entries)
                    part.target_files = chunk
                    part.signal_ids = sorted({s for p in chunk for s in by_file[p]})
                    owners.update(dict.fromkeys(chunk, part))
                    architect.append(part)
            else:
                item.target_files = sorted_new
                item.signal_ids = sorted({s for p in sorted_new for s in by_file[p]})
                item.entry_points = sorted(
                    {*item.entry_points, *(e for p in sorted_new for e in entries[p])}
                )
                owners.update(dict.fromkeys(sorted_new, item))
                deterministic.append(item)

        result = architect + _coalesce(_coalesce(deterministic), mixed=True)
        used_ids = set()
        for item in result:
            while item.slice_id in used_ids:
                item.slice_id = _key(item.slice_id, *item.target_files)
            used_ids.add(item.slice_id)
        result.sort(key=lambda item: (*order(item), item.slice_id))
        if self.cap is not None:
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
        author_files: dict[str, set[str]] = defaultdict(set)
        for item in initial:
            if item.assigned_agent_id:
                author_files[item.assigned_agent_id].update(item.target_files)
        existing = {
            key: AuditSlice.model_validate(value)
            for key, value in snapshot.get("slices", {}).items()
            if value["slice_type"] == "variant_expansion"
        }
        reserved_files = {path for item in existing.values() for path in item.target_files}
        active_variants = sum(s.status != "skipped_budget" for s in existing.values())
        available = MAX_VARIANT_SLICES - active_variants
        if self.cap is not None:
            active_count = active_variants + sum(
                item.status != "skipped_budget" for item in initial if item.slice_id not in existing
            )
            available = min(available, max(0, self.cap - active_count))
        matches = defaultdict(set)
        signals_by_file = defaultdict(set)
        for note in snapshot["custom_rules"]:
            author = note["author_agent_id"]
            payload = note["payload"]
            excluded = author_files[author] if author in author_files else covered
            for key in payload["signal_ids"]:
                signal = snapshot["signals"][key]
                if signal.get("triage_status", "pending") != "pending":
                    continue
                path = signal["file_path"]
                if path not in excluded and not TEST_PATH.search(path):
                    matches[author, payload["rule_name"]].add(path)
                    signals_by_file[path].add(key)
        assigned_variants: set[str] = set()
        result = []
        for (author, rule), files in sorted(matches.items()):
            for chunk in _chunks(sorted(files - assigned_variants), signals_by_file):
                assigned_variants.update(chunk)
                prior = existing.get(_key("variant", author, rule, *chunk))
                if prior is not None:
                    result.append((author, prior))
                    continue
                # Partial triage can change the chunk boundaries on resume.
                chunk = [path for path in chunk if path not in reserved_files]
                if not chunk:
                    continue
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
                            status="pending" if available > 0 else "skipped_budget",
                        ),
                    )
                )
                available -= 1
        return result
