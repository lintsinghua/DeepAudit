from datetime import UTC, datetime

import pytest

from eval.schema import ActualFinding, CaseMetrics, EvalCase, ExpectedFinding, SuiteReport
from eval.scorer import render_json_report, render_markdown_report, score_case, summarize_cases


def label(id="a", path="src/store.py", category="sqli", **kwargs):
    return ExpectedFinding(id=id, file_path=path, vulnerability_type=category, **kwargs)


def prediction(path="src/store.py", category="sql injection", **kwargs):
    return ActualFinding(title="Candidate", file_path=path, vulnerability_type=category, **kwargs)


def case(*expected, **kwargs):
    return EvalCase(
        case_id="sample",
        name="Sample",
        language="python",
        source_benchmark="golden_v1",
        repo_path="/fixtures/sample",
        expected_findings=list(expected),
        **kwargs,
    )


def report(*cases, engine="v1"):
    return SuiteReport(
        run_id=f"run-{engine}",
        engine=engine,
        model="model",
        reasoning_effort="max",
        suite_name="golden_v1",
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        cases=list(cases),
        summary=summarize_cases(cases),
    )


@pytest.mark.parametrize(
    ("aliases", "cwes"),
    [
        (["sqli", "SQL Injection", "sql_injection"], [89]),
        (["cmdi", "command_injection", "OS command injection"], [78]),
        (["path_traversal", "directory traversal", "LFI"], [22]),
        (["SSRF", "Server-Side Request Forgery"], [918]),
        (["idor", "bola", "broken access control", "auth_bypass"], [639, 284, 862]),
        (["deserialization", "insecure deserialization"], [502]),
        (["buffer_overflow", "integer-overflow", "memory_corruption"], [119, 120, 190, 787]),
        (["XSS", "cross-site scripting"], [79]),
        (["JWT", "weak_auth"], [347, 287]),
    ],
)
def test_type_and_cwe_aliases_in_either_direction(aliases, cwes):
    for alias in aliases:
        for cwe in cwes:
            expected = case(label(category=None, cwe_id=f"cWe-{cwe:04d}"))
            assert score_case(expected, [prediction(category=alias)], "v2").tp == 1
            actual = prediction(category="unclassified", cwe_id=f"CWE {cwe}: label")
            assert score_case(case(label(category=alias)), [actual], "v1").tp == 1


def test_tp_fp_fn_and_prediction_details():
    sample = case(label(), label("b", "handler.py", "xss"), label("c", "http.py", "ssrf"))
    results = [
        prediction(),
        prediction(),
        prediction("handler.py", "xss"),
        prediction("http.py", "jwt"),
    ]
    metrics = score_case(sample, results, "v2")
    assert (metrics.tp, metrics.fp, metrics.fn) == (2, 2, 1)
    assert (metrics.precision, metrics.recall, metrics.f1) == pytest.approx((1 / 2, 2 / 3, 4 / 7))
    assert [p.actual_index for p in metrics.matched_pairs] == [0, 2]
    assert metrics.unmatched_actual == [results[1], results[3]]
    assert [m.id for m in metrics.missed_expected] == ["c"]
    assert metrics.file_localization_hits == 2


def test_exact_unknown_categories_match_without_equating_unclassified_findings():
    assert (
        score_case(
            case(label(category=None, cwe_id="CWE-1234")),
            [prediction(category=None, cwe_id="1234")],
            "v1",
        ).tp
        == 1
    )
    assert (
        score_case(
            case(label(category="custom-rule")), [prediction(category="CUSTOM_RULE")], "v2"
        ).tp
        == 1
    )
    assert (
        score_case(case(label(category="unknown")), [prediction(category="unknown")], "v2").tp == 0
    )


@pytest.mark.parametrize(
    ("path", "start", "end", "matches"),
    [
        ("./src/other/../store.py", 65, 74, False),  # 26 lines before the expected start
        (r"src\store.py", 65, 75, True),
        ("/fixtures/sample/src/store.py", 136, 140, False),
        ("/fixtures/sample/src/store.py", 135, None, True),
        ("src/store.py:105-107", None, None, True),
        ("src/store.py#L210", None, None, False),
        ("src/store.py", None, None, True),
        ("another/store.py", 100, None, False),
        ("/outside/src/store.py", 100, None, False),
        ("../sibling/src/store.py", 100, None, False),
        (None, None, None, False),
    ],
)
def test_location_and_interval_boundaries(path, start, end, matches):
    expected = case(label(line_start=100, line_end=110, call_chain_files=["src/store.py"]))
    metrics = score_case(expected, [prediction(path, line_start=start, line_end=end)], "v1")
    assert (metrics.tp, metrics.fp, metrics.fn) == ((1, 0, 0) if matches else (0, 1, 1))


def test_broad_labels_and_cross_file_locations():
    sample = case(label(line_start=30, line_end=80, call_chain_files=["app.py"]))
    alternate = prediction("app.py", line_start=5000)
    primary = prediction(line_start=600)
    assert score_case(sample, [alternate], "v1").file_localization_hits == 0
    metrics = score_case(sample, [alternate, primary], "v1")
    assert metrics.tp == metrics.file_localization_hits == 1
    assert metrics.matched_pairs[0].actual_index == 1
    assert metrics.unmatched_actual == [alternate]


def test_windows_absolute_paths_and_legacy_prediction_fields():
    sample = case(label(category=None, cwe_id="89"))
    sample.repo_path = r"C:\fixtures\sample"
    actual = ActualFinding.model_validate(
        {"cwe": 89, "file": r"c:\fixtures\sample\src\store.py", "line": 7}
    )
    assert score_case(sample, [actual], "v1").tp == 1
    actual.file_path = r"D:\fixtures\sample\src\store.py"
    assert score_case(sample, [actual], "v1").tp == 0


def test_competing_matches_can_be_reassigned_to_recover_a_second_tp():
    # The first prediction is both a direct match for a and a chain match for b.
    sample = case(
        label(call_chain_files=["route.py"]),
        label("b", "other.py", call_chain_files=["src/store.py"]),
    )
    metrics = score_case(sample, [prediction(), prediction("route.py")], "v1")
    assert (metrics.tp, metrics.fp, metrics.fn) == (2, 0, 0)
    assert [p.expected_id for p in metrics.matched_pairs] == ["b", "a"]


def test_symbol_and_distance_break_file_ties():
    sample = case(label("near", line_start=20), label("symbol", line_start=30, symbol_name="load"))
    metrics = score_case(sample, [prediction(line_start=20, symbol_name="load")], "v2")
    assert metrics.matched_pairs[0].expected_id == "symbol"
    assert (
        score_case(sample, [prediction(line_start=29)], "v2").matched_pairs[0].expected_id
        == "symbol"
    )


def test_controls_pair_members_and_explicit_negative_assertions():
    vuln = case(label(), is_patched_pair=True, pair_id="pair")
    vuln_score = score_case(vuln, [prediction(), prediction("unrelated.py")], "v1")
    assert vuln_score.fp == 1 and vuln_score.patched_fp == 0 and not vuln_score.patched_fp_eligible
    fixed = case(is_patched_pair=True, pair_id="pair", forbidden_cwe_or_types=["CWE-89"])
    failed = score_case(fixed, [prediction(), prediction("other.py", "xss")], "v1")
    clean = score_case(case(is_negative_control=True), [], "v1")
    assert failed.patched_fp == failed.fp == 2
    assert clean.patched_fp == 0 and clean.patched_fp_eligible
    assert summarize_cases([clean, failed, vuln_score])["patched_fp_rate"] == 0.5
    # A forbidden CWE still wins when an engine also supplied a matching type.
    mixed = case(label(), forbidden_cwe_or_types=["CWE-79"])
    m = score_case(mixed, [prediction(cwe_id="79")], "v2")
    assert (m.tp, m.fp, m.fn, m.patched_fp) == (0, 1, 1, 0)


def test_rejected_findings_are_counted_but_never_scored_as_positive():
    sample = case(label(), label("x", "missing.py", "xss"))
    results = [
        prediction(critic_verdict="accepted", hard_gate_passed=True),
        prediction("missing.py", "xss", critic_verdict="rejected_fp"),
        prediction("spurious.py", critic_verdict=" REJECTED_FP ", hard_gate_passed=False),
        prediction("unrelated.py", critic_verdict="downgraded", evidence_chain=[{}]),
    ]
    m = score_case(sample, results, "v2")
    assert (m.tp, m.fp, m.fn, m.critic_rejected_count) == (1, 1, 1, 2)
    assert m.unmatched_actual == [results[-1]] and m.missed_expected[0].id == "x"
    assert m.chain_valid_count == 1 and m.hard_gate_evaluated_count == 2
    assert m.critic_intercepted_fp == 1  # The other rejection lost a true positive.
    summary = summarize_cases([m])
    assert summary["hard_gate_pass_rate"] == summary["critic_fp_interception_rate"] == 0.5
    negative = score_case(case(is_negative_control=True), results[1:3], "v2")
    assert negative.fp == negative.patched_fp == 0 and negative.critic_rejected_count == 2


def test_suite_aggregation_and_unavailable_telemetry():
    good = score_case(case(label()), [prediction()], "v1")
    bad = score_case(case(label(), label("b", "next.py")), [], "v1")
    good.tokens_prompt, good.tokens_cached, good.tokens_completion, good.tokens_total = 10, 6, 4, 14
    good.cost_usd, bad.cost_usd = 0.25, 0.0
    timeout = CaseMetrics(
        case_id="timed",
        engine="v1",
        status="timeout",
        duration_seconds=9,
        tokens_total=5,
        cost_usd=0.05,
        patched_fp_eligible=True,
    )
    s = summarize_cases([good, bad, timeout])
    assert (s["micro_precision"], s["micro_recall"], s["micro_f1"]) == pytest.approx(
        (1, 1 / 3, 0.5)
    )
    assert (s["macro_precision"], s["macro_recall"], s["macro_f1"]) == (0.5, 0.5, 0.5)
    assert (s["cases_completed"], s["cases_attempted"], s["avg_wall_clock_seconds"]) == (2, 3, 3)
    assert (s["tokens_prompt"], s["tokens_cached"], s["tokens_completion"], s["total_tokens"]) == (
        10,
        6,
        4,
        19,
    )
    assert s["cost_per_tp_usd"] == s["total_cost_usd"] == pytest.approx(0.3)
    assert (
        s["patched_fp_rate"] is s["hard_gate_pass_rate"] is s["critic_fp_interception_rate"] is None
    )
    timeout.cost_usd = None
    assert summarize_cases([timeout])["micro_f1"] is None
    assert summarize_cases([good, timeout])["total_cost_usd"] is None


def test_markdown_baseline_deltas_use_same_completed_cases_and_json_round_trips():
    sample = case(label(call_chain_files=["app.py"]))
    previous = score_case(sample, [prediction("app.py"), prediction("other.py")], "v1")
    current = score_case(sample, [prediction()], "v2")
    extra = CaseMetrics(case_id="x|y", engine="v2", status="error", error="missing\nsnapshot")
    old = report(previous, score_case(case(), [], "v1").model_copy(update={"case_id": "old-only"}))
    new = report(current, extra, engine="v2")
    md = render_markdown_report(new, old)
    assert "| Metric | Baseline | Current | Delta |" in md
    assert "| Micro precision | 50.00% | 100.00% | +50.00 pp |" in md
    assert "| File localization accuracy | 0.00% | 100.00% | +100.00 pp |" in md
    assert "| HardGate pass rate | — | — | — |" in md
    assert r"x\|y | error (missing snapshot) | —" in md
    assert "Baseline comparison" not in render_markdown_report(new)
    assert SuiteReport.model_validate_json(render_json_report(new)) == new
