"""Deterministic, one-to-one scoring of repository-local audit predictions."""

import posixpath
import re
from collections import deque
from collections.abc import Sequence
from pathlib import PurePosixPath, PureWindowsPath

from .schema import ActualFinding, CaseMetrics, EvalCase, ExpectedFinding, MatchedPair, SuiteReport

_ALIASES = {
    "sql_injection": ("sqli", "sql", "cwe_89"),
    "command_injection": ("cmdi", "os_command_injection", "shell_injection", "cwe_78"),
    "path_traversal": (
        "directory_traversal",
        "pathtraver",
        "lfi",
        "local_file_inclusion",
        "cwe_22",
    ),
    "ssrf": ("server_side_request_forgery", "cwe_918"),
    "broken_access_control": (
        "idor",
        "bola",
        "auth_bypass",
        "authorization_bypass",
        "missing_authorization",
        "insecure_direct_object_reference",
        "broken_object_level_authorization",
        "cwe_639",
        "cwe_284",
        "cwe_862",
    ),
    "deserialization": ("unsafe_deserialization", "insecure_deserialization", "cwe_502"),
    "memory_corruption": (
        "buffer_overflow",
        "integer_overflow",
        "heap_buffer_overflow",
        "stack_buffer_overflow",
        "out_of_bounds_write",
        "cwe_119",
        "cwe_120",
        "cwe_190",
        "cwe_787",
    ),
    "xss": (
        "cross_site_scripting",
        "reflected_xss",
        "stored_xss",
        "dom_xss",
        "xss_reflected",
        "xss_stored",
        "xss_dom",
        "cwe_79",
    ),
    "jwt": ("weak_auth", "improper_authentication", "jwt_verification", "cwe_347", "cwe_287"),
    "weak_crypto": (
        "crypto",
        "weak_encryption",
        "broken_crypto",
        "insecure_crypto",
        "weak_cipher",
        "cwe_327",
    ),
    "weak_hash": ("hash", "weak_hashing", "insecure_hash", "broken_hash", "cwe_328"),
    "ldap_injection": ("ldapi", "ldap", "cwe_90"),
    "insecure_cookie": (
        "securecookie",
        "cookie_without_secure_flag",
        "sensitive_cookie_without_secure",
        "insecure_cookie_flag",
        "cwe_614",
    ),
    "trust_boundary_violation": ("trustbound", "trust_boundary", "cwe_501"),
    "weak_randomness": (
        "weakrand",
        "weak_random",
        "insecure_random",
        "predictable_random",
        "cwe_330",
    ),
    "xpath_injection": ("xpathi", "xpath", "cwe_643"),
    "code_injection": ("codeinj", "eval_injection", "arbitrary_code_execution", "cwe_94"),
    "open_redirect": ("redirect", "unvalidated_redirect", "url_redirect", "cwe_601"),
    "xxe": ("xml_external_entity", "xml_injection", "cwe_611"),
}
_CATEGORY = {alias: key for key, aliases in _ALIASES.items() for alias in (key, *aliases)}
_LINE_TOLERANCE = 25
_PATH_LINE = re.compile(r"(?::|#L)(\d+)(?:-L?(\d+))?$", re.IGNORECASE)


def normalize_category(value: str | None) -> str:
    label = re.sub(r"[\W_]+", "_", (value or "").casefold()).strip("_")
    if label in {"", "none", "n_a", "na", "unknown", "other", "vulnerability", "finding", "issue"}:
        return ""
    cwe = re.search(r"(?:^|_)cwe_?0*(\d+)(?:_|$)", label)
    if cwe or label.isdecimal():
        label = f"cwe_{int(cwe[1] if cwe else label)}"
    return _CATEGORY.get(label, label)


def _categories(finding: ExpectedFinding | ActualFinding) -> set[str]:
    return {normalize_category(finding.vulnerability_type), normalize_category(finding.cwe_id)} - {
        ""
    }


def _location(path: str | None, root: str) -> tuple[str, int | None, int | None]:
    value = (path or "").strip().replace("\\", "/")
    location = _PATH_LINE.search(value)
    if location:
        value = value[: location.start()]
    value = posixpath.normpath(value)
    root = posixpath.normpath(root.replace("\\", "/"))
    path_type = PureWindowsPath if PureWindowsPath(value).drive else PurePosixPath
    path = path_type(value)
    if path.is_absolute():
        try:
            value = path.relative_to(path_type(root)).as_posix()
        except ValueError:
            value = ""
    if value in {".", ".."} or value.startswith("../"):
        value = ""
    return (
        value,
        int(location[1]) if location else None,
        int(location[2]) if location and location[2] else None,
    )


def _span(start: int | None, end: int | None) -> tuple[int, int] | None:
    lines = [line for line in (start, end) if line and line > 0]
    return (min(lines), max(lines)) if lines else None


def _assign(edges: list[tuple[tuple, int, int]]) -> dict[int, int]:
    """Prefer the strongest edges, then repair any greedy matches that cost a TP."""
    choices: dict[int, list[int]] = {}
    by_actual: dict[int, int] = {}
    by_expected: dict[int, int] = {}
    for _, a, e in sorted(edges):
        choices.setdefault(a, []).append(e)
        if a not in by_actual and e not in by_expected:
            by_actual[a], by_expected[e] = e, a

    for start in choices:
        if start in by_actual:
            continue
        pending = deque([start])
        parent: dict[int, int] = {}  # Expected index -> actual index that reached it.
        free_expected = None
        while pending and free_expected is None:
            actual = pending.popleft()
            for expected in choices[actual]:
                if expected in parent:
                    continue
                parent[expected] = actual
                if expected not in by_expected:
                    free_expected = expected
                    break
                pending.append(by_expected[expected])
        while free_expected is not None:
            actual = parent[free_expected]
            previous = by_actual.get(actual)
            by_actual[actual], by_expected[free_expected] = free_expected, actual
            free_expected = previous
    return by_actual


def _match(
    case: EvalCase,
    expected: Sequence[ExpectedFinding],
    predictions: dict[int, ActualFinding],
) -> list[MatchedPair]:
    labels = []
    for e in expected:
        path, start, end = _location(e.file_path, case.repo_path)
        chain = {_location(p, case.repo_path)[0] for p in e.call_chain_files}
        labels.append(
            (_categories(e), path, chain, _span(e.line_start or start, e.line_end or end))
        )

    forbidden = {normalize_category(label) for label in case.forbidden_cwe_or_types}
    edges = []
    direct_matches = set()
    for a, actual in predictions.items():
        categories = _categories(actual)
        path, start, end = _location(actual.file_path, case.repo_path)
        if not path or categories & forbidden:
            continue
        span = _span(actual.line_start or start, actual.line_end or end)
        for i, (types, primary, chain, target) in enumerate(labels):
            direct = path == primary
            if not categories & types or (not direct and path not in chain):
                continue
            distance = float("inf")
            if direct and span and target:
                distance = max(0, span[0] - target[1], target[0] - span[1])
                # Labels spanning at least 51 lines provide file-level supervision.
                if distance > _LINE_TOLERANCE and target[1] - target[0] < 2 * _LINE_TOLERANCE:
                    continue
            same_symbol = bool(actual.symbol_name and actual.symbol_name == expected[i].symbol_name)
            edges.append(((not direct, not same_symbol, distance), a, i))
            if direct:
                direct_matches.add((a, i))
    return [
        MatchedPair(
            expected_id=expected[e].id,
            actual_index=a,
            actual=predictions[a],
            file_match=(a, e) in direct_matches,
        )
        for a, e in sorted(_assign(edges).items())
    ]


def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    return tp / max(1, tp + fp), tp / max(1, tp + fn), 2 * tp / max(1, 2 * tp + fp + fn)


def score_case(case: EvalCase, actual: Sequence[ActualFinding], engine: str) -> CaseMetrics:
    """Score accepted predictions first. Each expected finding can earn at most one TP."""
    positive, rejected = {}, {}
    for i, finding in enumerate(actual):
        bucket = (
            rejected
            if (finding.critic_verdict or "").strip().lower() == "rejected_fp"
            else positive
        )
        bucket[i] = finding
    pairs = _match(case, case.expected_findings, positive)
    matched = {p.actual_index for p in pairs}
    found = {p.expected_id for p in pairs}
    missed = [e for e in case.expected_findings if e.id not in found]
    unmatched = [f for i, f in positive.items() if i not in matched]
    tp, fp, fn = len(pairs), len(unmatched), len(missed)
    precision, recall, f1 = _prf(tp, fp, fn)
    return CaseMetrics(
        case_id=case.case_id,
        engine=engine,
        tp=tp,
        fp=fp,
        fn=fn,
        patched_fp_eligible=case.patched_fp_eligible,
        patched_fp=fp if case.patched_fp_eligible else 0,
        precision=precision,
        recall=recall,
        f1=f1,
        file_localization_hits=sum(p.file_match for p in pairs),
        chain_valid_count=sum(f.hard_gate_passed is True for f in actual),
        hard_gate_evaluated_count=sum(f.hard_gate_passed is not None for f in actual),
        critic_reviewed_count=sum(
            (f.critic_verdict or "").strip().lower() in {"accepted", "downgraded", "rejected_fp"}
            for f in actual
        ),
        critic_rejected_count=len(rejected),
        critic_intercepted_fp=len(rejected) - len(_match(case, missed, rejected)),
        matched_pairs=pairs,
        unmatched_actual=unmatched,
        missed_expected=missed,
    )


def summarize_cases(cases: Sequence[CaseMetrics]) -> dict:
    """Quality uses completed cases. Cost, tokens and wall time include all attempts."""
    ok = [c for c in cases if c.status == "ok"]
    tp, fp, fn = (sum(getattr(c, key) for c in ok) for key in ("tp", "fp", "fn"))
    controls = [c for c in ok if c.patched_fp_eligible]
    gate_count = sum(c.hard_gate_evaluated_count for c in ok)
    intercepted = sum(c.critic_intercepted_fp for c in ok)
    reviewed = sum(c.critic_reviewed_count for c in ok)
    cost = sum(c.cost_usd for c in cases) if all(c.cost_usd is not None for c in cases) else None
    micro = _prf(tp, fp, fn)
    summary = {
        "cases_completed": len(ok),
        "cases_attempted": len(cases),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "patched_fp_rate": sum(c.patched_fp > 0 for c in controls) / len(controls)
        if controls
        else None,
        "localization_accuracy": sum(c.file_localization_hits for c in ok) / tp if tp else None,
        "hard_gate_pass_rate": sum(c.chain_valid_count for c in ok) / gate_count
        if gate_count
        else None,
        "critic_fp_interception_rate": intercepted / (intercepted + fp)
        if reviewed and intercepted + fp
        else None,
        "total_cost_usd": cost,
        "cost_per_tp_usd": cost / tp if tp and cost is not None else None,
        "avg_wall_clock_seconds": sum(c.duration_seconds for c in cases) / len(cases)
        if cases
        else None,
    }
    for metric, value in zip(("precision", "recall", "f1"), micro, strict=True):
        summary[f"micro_{metric}"] = value if ok else None
        summary[f"macro_{metric}"] = sum(getattr(c, metric) for c in ok) / len(ok) if ok else None
    for part in ("prompt", "cached", "completion", "total"):
        summary["total_tokens" if part == "total" else f"tokens_{part}"] = sum(
            getattr(c, f"tokens_{part}") for c in cases
        )
    return summary


_REPORT_METRICS = (
    ("Micro precision", "micro_precision", "%"),
    ("Micro recall", "micro_recall", "%"),
    ("Micro F1", "micro_f1", "%"),
    ("Macro precision", "macro_precision", "%"),
    ("Macro recall", "macro_recall", "%"),
    ("Macro F1", "macro_f1", "%"),
    ("Patched-FP rate", "patched_fp_rate", "%"),
    ("File localization accuracy", "localization_accuracy", "%"),
    ("HardGate pass rate", "hard_gate_pass_rate", "%"),
    ("Critic FP interception rate", "critic_fp_interception_rate", "%"),
    ("Prompt tokens", "tokens_prompt", "d"),
    ("Cached tokens", "tokens_cached", "d"),
    ("Completion tokens", "tokens_completion", "d"),
    ("Total tokens", "total_tokens", "d"),
    ("Total cost (USD)", "total_cost_usd", ".6f"),
    ("Cost per TP (USD)", "cost_per_tp_usd", ".6f"),
    ("Avg wall-clock seconds", "avg_wall_clock_seconds", ".2f"),
)


def _format(value: float | int | None, fmt: str, delta: bool = False) -> str:
    if value is None:
        return "—"
    sign = "+" if delta else ""
    if fmt == "%":
        return f"{100 * value:{sign}.2f}{' pp' if delta else '%'}"
    return format(value, sign + fmt)


def _cell(value: str) -> str:
    return " ".join(value.splitlines()).replace("\\", "\\\\").replace("|", r"\|")


def render_json_report(report: SuiteReport) -> str:
    return report.model_dump_json(indent=2) + "\n"


def render_markdown_report(report: SuiteReport, baseline: SuiteReport | None = None) -> str:
    summary = report.summary
    lines = [
        f"# {_cell(report.suite_name)} audit evaluation",
        "",
        f"{_cell(report.engine)} / {_cell(report.model)} / reasoning effort {_cell(report.reasoning_effort)}",
        "",
        f"Run {_cell(report.run_id)} at {report.timestamp.isoformat()}",
        "",
        f"Completed {summary['cases_completed']} of {summary['cases_attempted']} cases.",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
    ]
    for label, key, fmt in _REPORT_METRICS:
        lines.append(f"| {label} | {_format(summary.get(key), fmt)} |")
    lines.extend(
        [
            "",
            "## Cases",
            "",
            "| Case | Status | TP | FP | FN | Patched FP | File hits | F1 | Seconds |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for c in report.cases:
        status = c.status + (f" ({_cell(c.error)})" if c.error else "")
        scores = [str(n) for n in (c.tp, c.fp, c.fn, c.patched_fp, c.file_localization_hits)]
        scores.append(_format(c.f1, "%"))
        if c.status != "ok":
            scores = ["—"] * len(scores)
        lines.append(
            f"| {_cell(c.case_id)} | {status} | {' | '.join(scores)} | {c.duration_seconds:.2f} |"
        )
    lines += [
        "",
        "Quality metrics use completed cases. Per-case precision, recall and F1 use zero for an empty denominator.",
        "Patched-FP rate counts controls with at least one false positive. Localization counts primary-file hits among true positives.",
        "HardGate uses recorded gate outcomes. Critic interception counts ground-truth false positives removed before reporting.",
        "Cached tokens are included in prompt tokens. Usage and elapsed time include failed attempts. A dash means unavailable.",
    ]
    if baseline:
        lines += ["", "## Baseline comparison", ""]
        old = {c.case_id: c for c in baseline.cases if c.status == "ok"}
        common = [c for c in report.cases if c.status == "ok" and c.case_id in old]
        if common and baseline.suite_name == report.suite_name:
            previous = summarize_cases([old[c.case_id] for c in common])
            current = summarize_cases(common)
            lines += [
                f"Baseline {_cell(baseline.run_id)} ({_cell(baseline.engine)} / {_cell(baseline.model)}). "
                f"Both runs completed {len(common)} common case(s).",
                "",
                "| Metric | Baseline | Current | Delta |",
                "| --- | ---: | ---: | ---: |",
            ]
            for label, key, fmt in _REPORT_METRICS:
                before, after = previous[key], current[key]
                delta = after - before if before is not None and after is not None else None
                lines.append(
                    f"| {label} | {_format(before, fmt)} | {_format(after, fmt)} | {_format(delta, fmt, True)} |"
                )
        else:
            lines.append("Comparison requires completed cases in common from the same suite.")
    return "\n".join(lines) + "\n"
