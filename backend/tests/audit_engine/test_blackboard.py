import asyncio
import json
from pathlib import Path

import pytest
from app.services.audit_engine.blackboard import (
    ArtifactStore,
    AuditBlackboard,
    AuditSlice,
    CandidateFinding,
    CustomTaintSpec,
    DefensePrimitive,
    EvidenceStep,
    FunctionSummary,
    HardGateValidator,
    SastSignal,
)

GOLDEN = Path(__file__).resolve().parents[2] / "eval/fixtures/golden_v1/py_flask_sqli_chain"


def candidate(finding_id="f1"):
    steps = [
        EvidenceStep(
            step=1,
            role="source",
            file_path="app.py",
            line_start=16,
            line_end=16,
            symbol="department_report",
            code_snippet='dept = request.args.get("dept", "")',
            explanation="Read the department argument.",
        ),
        EvidenceStep(
            step=2,
            role="propagator",
            file_path="services/user_service.py",
            line_start=14,
            line_end=14,
            symbol="UserService.list_by_department",
            code_snippet="return self.qb.run_report_query(cleaned, direction)",
            explanation="Forward the department to the query builder.",
        ),
        EvidenceStep(
            step=3,
            role="sink",
            file_path="db/query_builder.py",
            line_start=22,
            line_end=22,
            symbol="QueryBuilder::run_report_query()",
            code_snippet="cur.execute(sql)",
            explanation="Execute the report query.",
        ),
    ]
    return CandidateFinding(
        finding_id=finding_id,
        slice_id="slice1",
        signal_id="signal1",
        author_agent_id="reviewer",
        title="Department report query",
        vulnerability_type="SQL injection",
        cwe_id="CWE-89",
        severity="high",
        file_path=steps[-1].file_path,
        line_start=22,
        line_end=22,
        symbol_name="QueryBuilder.run_report_query",
        evidence_chain=steps,
    )


def function(key="UserService.list_by_department", filename="services/user_service.py"):
    return FunctionSummary(
        symbol_key=key,
        signature=f"{key}(department, direction)",
        file_path=filename,
        taint_propagation="forwards the department",
        sanitizes=["sort direction"],
        sinks_reached=["run_report_query"],
        auth_checks=["requires_user"],
        author_agent_id="A",
    )


async def test_concurrent_tasks_deduplicate_and_keep_richest_chain(tmp_path):
    board = AuditBlackboard("task", tmp_path)
    first = candidate()
    first.evidence_chain = [first.evidence_chain[-1]]
    first.hard_gate_passed = True
    saved = await board.add_finding(first)

    async def submit(index):
        finding = candidate(f"duplicate-{index}")
        finding.vulnerability_type = "SQLi" if index % 2 else "sql_injection"
        finding.file_path = (
            r".\db\query_builder.py" if index % 2 else "/workspace/db/query_builder.py"
        )
        if index % 3 == 0:
            finding.evidence_chain.pop(0)
        return await board.add_finding(finding)

    results = await asyncio.gather(*(submit(i) for i in range(60)))
    assert {item.finding_id for item in results} == {"f1"}
    assert {item.fingerprint for item in results} == {saved.fingerprint}
    stored = await board.get_finding("f1")
    assert [s.role for s in stored.evidence_chain] == ["source", "propagator", "sink"]
    assert not stored.hard_gate_passed
    stored.evidence_chain.clear()
    first.evidence_chain.clear()
    assert len((await board.get_finding("f1")).evidence_chain) == 3
    assert len((await board.to_snapshot())["findings"]) == 1


async def test_root_cause_uses_type_case_sensitive_path_symbol_or_line_bucket(tmp_path):
    board = AuditBlackboard("task", tmp_path)
    base = candidate()
    base.symbol_name = None
    one = await board.add_finding(base)
    same_bucket = base.model_copy(update={"finding_id": "two", "line_start": 25, "line_end": 25})
    assert (await board.add_finding(same_bucket)).fingerprint == one.fingerprint
    for i, change in enumerate(
        [
            {"line_start": 31},
            {"symbol_name": "otherFunction"},
            {"file_path": "db/Query_builder.py"},
            {"vulnerability_type": "authz"},
        ]
    ):
        different = base.model_copy(update={"finding_id": str(i), **change})
        assert (await board.add_finding(different)).finding_id == str(i)
    assert len((await board.to_snapshot())["findings"]) == 5
    with pytest.raises(ValueError, match="another root cause"):
        await board.add_finding(base.model_copy(update={"file_path": "unrelated.py"}))


async def test_revalidating_the_same_finding_can_revoke_a_gate_pass(tmp_path):
    board = AuditBlackboard("review", tmp_path)
    finding = candidate()
    assert HardGateValidator(GOLDEN).validate(finding)[0]
    await board.add_finding(finding)
    finding.hard_gate_passed = False
    finding.hard_gate_errors = ["Source changed since the previous checkpoint"]
    updated = await board.add_finding(finding)
    assert not updated.hard_gate_passed and updated.hard_gate_errors == finding.hard_gate_errors


async def test_summary_cache_and_entry_points_are_shared_only_within_task(tmp_path):
    board = AuditBlackboard("one", tmp_path / "one")
    other = AuditBlackboard("two", tmp_path / "two")
    await asyncio.gather(
        *(board.put_function_summary(function(str(i))) for i in range(40)),
        *(board.add_entry_point("GET /report") for _ in range(20)),
    )
    summary = function()
    await board.put_function_summary(summary)
    summary.auth_checks.clear()
    hit = await board.get_function_summary(summary.symbol_key)
    assert hit.auth_checks == ["requires_user"]
    hit.sanitizes.clear()
    assert (await board.get_function_summary(summary.symbol_key)).sanitizes == ["sort direction"]
    assert (await board.get_function_summary("absent")) is None
    assert (await other.get_function_summary(summary.symbol_key)) is None
    assert (await board.to_snapshot())["entry_points"] == ["GET /report"]
    assert len((await board.to_snapshot())["function_summaries"]) == 41


async def test_checkpoint_restores_notes_records_indexes_and_disk_artifacts(tmp_path):
    board = AuditBlackboard("checkpoint", tmp_path)
    defense = DefensePrimitive(
        id="d",
        name="RequireUser",
        category="auth",
        scope="/reports",
        confidence=0.9,
        file_path="auth.py",
        line_start=10,
        description="Validates the session.",
    )
    await board.add_defense_primitive(defense)
    await board.set_taint_spec(
        CustomTaintSpec(
            sources=[{"symbol": "input"}],
            sinks=[{"symbol": "query"}],
            sanitizers=[{"symbol": "allow_sort"}],
            notes="report rules",
        )
    )
    await board.add_entry_point("GET /reports")
    await board.put_function_summary(function())
    await board.put_function_summary(function("irrelevant", "vendor.py"))
    await board.add_slice(
        AuditSlice(
            slice_id="slice1",
            slice_type="entrypoint_module",
            title="Report",
            priority="P0",
            signal_ids=["signal1"],
        )
    )
    await board.add_signal(
        SastSignal(
            signal_id="signal1",
            tool_name="semgrep",
            rule_id="report",
            severity="high",
            file_path="db/query_builder.py",
            line_start=22,
            line_end=22,
            message="Inspect the query",
            cluster_key="cluster",
        )
    )
    await board.add_finding(candidate())
    artifact = await board.artifacts.store_output("x\n" * 241)
    path = tmp_path / "checkpoint.json"
    snapshot = await board.to_snapshot(path)
    assert json.loads(path.read_text()) == snapshot
    restored = await AuditBlackboard.from_snapshot(path, tmp_path)
    assert await restored.to_snapshot() == snapshot
    assert await restored.artifacts.read_artifact(artifact.artifact_id, 240, 5) == "x\n"
    assert (await restored.add_finding(candidate("duplicate"))).finding_id == "f1"
    recovered = await AuditBlackboard.from_snapshot(snapshot, tmp_path)
    snapshot["entry_points"].clear()
    assert (await recovered.to_snapshot())["entry_points"] == ["GET /reports"]
    digest = await recovered.render_prompt_digest(relevant_files=["./services/user_service.py"])
    for value in (
        "RequireUser",
        "/reports",
        "input",
        "query",
        "allow_sort",
        "report rules",
        "GET /reports",
        "UserService.list_by_department",
        "forwards the department",
        "sort direction",
        "requires_user",
    ):
        assert value in digest
    assert "irrelevant" not in digest
    defense.description = "context " * 3000
    await recovered.add_defense_primitive(defense)
    for budget in [0, 1, 30, 300, 4000]:
        assert len(await recovered.render_prompt_digest(budget)) <= budget
    compact = await recovered.render_prompt_digest(400)
    assert all(
        heading in compact
        for heading in ("Defenses", "Custom taint spec", "Entry points", "Function summaries")
    )


@pytest.mark.parametrize(
    ("text", "spills", "lines"),
    [
        ("", False, 0),
        ("界" * 12000, False, 1),
        ("界" * 12001, True, 1),
        ("x\n" * 240, False, 240),
        ("x\r\n" * 240 + "last", True, 241),
    ],
    ids=["empty", "12000-chars", "12001-chars", "240-lines", "241-lines"],
)
async def test_artifact_thresholds_are_strict_and_count_characters(tmp_path, text, spills, lines):
    store = ArtifactStore(tmp_path)
    result = await store.store_output(text)
    assert result.total_chars == len(text) and result.total_lines == lines
    assert bool(result.artifact_id) == spills
    assert store.directory.exists() == spills
    if spills:
        assert text.startswith(result.preview)
        assert len(result.preview) <= 1000 and result.preview != text
        assert await store.read_artifact(result.artifact_id, 0, 1000) == text
    else:
        assert result.preview == text


async def test_artifact_pages_are_lossless_and_confined(tmp_path):
    store = ArtifactStore(tmp_path)
    lines = [f"{i} 日本語\r\n" for i in range(280)]
    lines[-1] = "end"
    results = await asyncio.gather(*(store.store_output("".join(lines)) for _ in range(4)))
    assert len({r.artifact_id for r in results}) == 4
    key = results[0].artifact_id
    assert (tmp_path / ".audit_artifacts" / f"{key}.txt").read_bytes() == "".join(lines).encode()
    assert await store.read_artifact(key, 113, 2) == "".join(lines[113:115])
    assert await store.read_artifact(key, 279, 10) == "end"
    assert await store.read_artifact(key, 500, 10) == await store.read_artifact(key, 0, 0) == ""
    with pytest.raises(ValueError):
        await store.read_artifact("../other")
    with pytest.raises(ValueError):
        await store.read_artifact(key, -1, 10)
    with pytest.raises(FileNotFoundError):
        await ArtifactStore(tmp_path / "other").read_artifact(key)


def test_hard_gate_accepts_real_golden_chain_and_returns_source_indentation():
    finding = candidate()
    gate = HardGateValidator(GOLDEN)
    passed, errors, repaired = gate.validate(finding)
    assert passed and finding.hard_gate_passed and errors == finding.hard_gate_errors == []
    assert repaired[1] == '    dept = request.args.get("dept", "")'
    assert repaired[3] == "        cur.execute(sql)"
    assert finding.evidence_chain[-1].code_snippet == "cur.execute(sql)"


async def test_digest_prioritizes_submitted_candidates_in_scope_and_omits_rejections(tmp_path):
    board = AuditBlackboard("task", tmp_path)
    base = candidate()
    await board.add_finding(base.model_copy(update={"critic_verdict": "rejected_fp"}))
    assert "Submitted candidates" not in await board.render_prompt_digest()
    await board.add_finding(
        base.model_copy(update={"finding_id": "a", "file_path": "other.py", "cwe_id": None})
    )
    await board.add_finding(
        base.model_copy(update={"finding_id": "z", "file_path": "./app.py", "title": "x" * 100})
    )
    digest = await board.render_prompt_digest(relevant_files=["/workspace/app.py"])
    candidates = digest.split("Submitted candidates\n")[1].splitlines()
    assert [line.strip() for line in candidates] == [
        f"z [high] CWE-89 ./app.py:22 {'x' * 90}",
        "a [high] SQL injection other.py:22 Department report query",
    ]


@pytest.mark.parametrize(
    "filename",
    [
        "docker-compose.prod.yml",
        ".env.production",
        "Dockerfile.dev",
        "Makefile",
        "service.PROPERTIES",
    ],
)
def test_hard_gate_accepts_descriptive_config_symbols_only_with_verbatim_located_evidence(
    tmp_path, filename
):
    (tmp_path / filename).write_text("first\nsetting=value\n")
    step = EvidenceStep(
        step=1,
        role="source",
        file_path=filename,
        line_start=2,
        line_end=2,
        symbol="production configuration setting",
        code_snippet="setting=value",
        explanation="Setting.",
    )
    finding = candidate().model_copy(
        update={"file_path": filename, "line_start": 2, "line_end": 2, "evidence_chain": [step]}
    )
    gate = HardGateValidator(tmp_path)
    assert gate.validate(finding)[:2] == (True, [])
    for change, error in [
        ({"code_snippet": "setting = value"}, "snippet"),
        ({"code_snippet": "setting=val"}, "snippet"),
        ({"code_snippet": "first"}, "snippet"),
        ({"line_end": 3}, "line range"),
        ({"file_path": "absent.yml"}, "absent.yml"),
    ]:
        finding.evidence_chain = [step.model_copy(update=change)]
        passed, errors, _ = gate.validate(finding)
        assert not passed and any(error in message for message in errors)


def test_hard_gate_validates_exact_mybatis_sql_evidence(tmp_path):
    path = "UserMapper.xml"
    sql = "SELECT id FROM users ORDER BY ${sort}"
    (tmp_path / path).write_text(
        f'<mapper namespace="demo.Users">\n<select id="list">\n{sql}\n</select>\n</mapper>'
    )
    step = EvidenceStep(
        step=1,
        role="sink",
        file_path=path,
        line_start=3,
        line_end=3,
        symbol="demo.Users.list",
        code_snippet=sql,
        explanation="Sort expression.",
    )
    finding = candidate().model_copy(
        update={"file_path": path, "line_start": 3, "line_end": 3, "evidence_chain": [step]}
    )
    gate = HardGateValidator(tmp_path)
    assert gate.validate(finding)[:2] == (True, [])
    for change in (
        {"code_snippet": sql.replace("${sort}", "#{sort}")},
        {"line_start": 2, "line_end": 2},
    ):
        finding.evidence_chain = [step.model_copy(update=change)]
        assert not gate.validate(finding)[0]


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"file_path": "not/a/module.py"}, "not/a/module.py"),
        ({"file_path": "services"}, "not a project file"),
        ({"line_start": 0}, "line range"),
        ({"line_start": 17, "line_end": 16}, "line range"),
        ({"line_end": 2000}, "line range"),
        ({"code_snippet": ""}, "snippet"),
        ({"code_snippet": 'dept = request.args.fabricated("dept", "")'}, "snippet"),
        ({"code_snippet": 'dept = request.args.get("unknown", "")'}, "snippet"),
        ({"symbol": "department_rep"}, "symbol"),
        ({"line_start": 8, "line_end": 8}, "snippet"),
    ],
)
def test_hard_gate_rejects_invalid_intermediate_evidence(update, message):
    finding = candidate()
    finding.hard_gate_passed = True
    finding.evidence_chain[0] = finding.evidence_chain[0].model_copy(update=update)
    passed, errors, repaired = HardGateValidator(GOLDEN).validate(finding)
    assert not passed and not finding.hard_gate_passed
    assert any("Step 1" in e and message in e for e in errors)
    assert finding.hard_gate_errors == errors
    if "snippet" in message:
        assert 1 not in repaired


@pytest.mark.parametrize(
    "change",
    [
        {"file_path": None},
        {"file_path": "missing"},
        {"line_start": None},
        {"line_end": 3000},
        {"file_path": "app.py", "line_start": 2, "line_end": 2},
    ],
)
def test_hard_gate_rejects_invalid_or_unanchored_primary_location(change):
    finding = candidate().model_copy(update=change)
    passed, errors, _ = HardGateValidator(GOLDEN).validate(finding)
    assert not passed and any("Primary location" in error for error in errors)


def test_hard_gate_empty_chain_multiple_errors_and_revalidation():
    gate = HardGateValidator(GOLDEN)
    finding = candidate()
    chain, finding.evidence_chain = finding.evidence_chain, []
    assert gate.validate(finding)[:2] == (False, ["Evidence chain is empty"])
    finding.evidence_chain = [
        s.model_copy(update={"code_snippet": "never_present()", "symbol": "never_present"})
        for s in chain
    ]
    passed, errors, _ = gate.validate(finding)
    assert not passed and sum("snippet" in error for error in errors) == 3
    assert "Primary location is not covered by an evidence step" in errors
    finding.evidence_chain = chain
    assert gate.validate(finding)[:2] == (True, []) and not finding.hard_gate_errors


def test_hard_gate_rejects_escape_and_symlink_to_external_file(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "external.py"
    outside.write_text("real_symbol()\n")
    (root / "linked.py").symlink_to(outside)
    for name in ("linked.py", "../external.py", str(outside)):
        step = EvidenceStep(
            step=1,
            role="source",
            file_path=name,
            line_start=1,
            line_end=1,
            symbol="real_symbol",
            code_snippet="real_symbol()",
            explanation="Claim.",
        )
        finding = candidate().model_copy(
            update={"file_path": name, "line_start": 1, "line_end": 1, "evidence_chain": [step]}
        )
        passed, errors, repaired = HardGateValidator(root).validate(finding)
        assert not passed and len(errors) == 2 and not repaired


def test_hard_gate_accepts_three_line_drift_and_trimmed_comments(tmp_path):
    path = tmp_path / "a.py"
    path.write_text(
        "def qualified():\n    pass\n\n\n\n    x = f(1)  # first\n    y = g(x)  # second\n"
    )
    step = EvidenceStep(
        step=1,
        role="source",
        file_path="/workspace/a.py",
        line_start=3,
        line_end=4,
        symbol="module.qualified()",
        code_snippet="x=f(1)\ny=g(x)",
        explanation="Context.",
    )
    finding = candidate().model_copy(
        update={"file_path": "a.py", "line_start": 6, "line_end": 7, "evidence_chain": [step]}
    )
    gate = HardGateValidator(tmp_path)
    passed, errors, repaired = gate.validate(finding)
    assert passed and not errors and repaired[1] == "    x = f(1)  # first\n    y = g(x)  # second"
    path.write_text("# x = f(1)\n# y = g(x)\n\n\n\n\n\n")
    assert not gate.validate(finding)[0]


@pytest.mark.parametrize(
    ("filename", "source", "snippet"),
    [
        ("math.py", "result = total // count\n", "result = total // invented"),
        ("entry.js", "/*\n\n\n\n\n  writeData(value);\n\n\n\n\n*/\n", "writeData(value);"),
        ("notes.py", 'note = "save(value)"\n', "save(value)"),
    ],
)
def test_hard_gate_distinguishes_operators_comments_and_string_contents(
    tmp_path, filename, source, snippet
):
    (tmp_path / filename).write_text(source)
    line = 6 if filename == "entry.js" else 1
    step = EvidenceStep(
        step=1,
        role="source",
        file_path=filename,
        line_start=line,
        line_end=line,
        code_snippet=snippet,
        explanation="Claim.",
    )
    finding = candidate().model_copy(
        update={
            "file_path": filename,
            "line_start": line,
            "line_end": line,
            "evidence_chain": [step],
        }
    )
    assert not HardGateValidator(tmp_path).validate(finding)[0]


def test_hard_gate_accepts_inline_php_snippets_with_string_literals(tmp_path):
    php_code = "<?php\n$profile = $controller->loadProfile($_COOKIE['user_profile'] ?? '');\n"
    (tmp_path / "index.php").write_text(php_code)
    step = EvidenceStep(
        step=1,
        role="source",
        file_path="index.php",
        line_start=2,
        line_end=2,
        code_snippet="$profile = $controller->loadProfile($_COOKIE['user_profile'] ?? '');",
        explanation="Cookie source without <?php prefix.",
    )
    finding = candidate().model_copy(
        update={
            "file_path": "index.php",
            "line_start": 2,
            "line_end": 2,
            "evidence_chain": [step],
        }
    )
    passed, errors, _ = HardGateValidator(tmp_path).validate(finding)
    assert passed, errors


@pytest.mark.parametrize(
    ("line", "symbol", "snippet", "valid"),
    [
        (2, None, 'v-html="caption"', True),
        (6, "display", 'return format("label", value);', True),
        (6, "unrelated", 'return format("label", value);', False),
        (6, "display", 'return format("other", value);', False),
        (8, None, "discard(value)", False),
    ],
)
def test_hard_gate_vue_template_and_script_evidence(tmp_path, line, symbol, snippet, valid):
    path = "Panel.VUE"
    (tmp_path / path).write_text("""<template>
  <div v-html="caption" />
</template>
<script setup lang="ts">
function display(value: string) {
  return format("label", value); // keep the label
}
const note = "discard(value)";
</script>
""")
    step = EvidenceStep(
        step=1,
        role="sink",
        file_path=path,
        line_start=line,
        line_end=line,
        symbol=symbol,
        code_snippet=snippet,
        explanation="Cited component line.",
    )
    finding = candidate().model_copy(
        update={
            "file_path": path,
            "line_start": line,
            "line_end": line,
            "evidence_chain": [step],
        }
    )
    passed, errors, _ = HardGateValidator(tmp_path).validate(finding)
    assert passed is valid, errors
