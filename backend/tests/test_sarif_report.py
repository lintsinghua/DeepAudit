from types import SimpleNamespace

from app.models.agent_task import CriticVerdict
from app.services.audit_engine.persistence import build_sarif_report


def _finding(**overrides):
    values = {
        "id": "f1",
        "title": "SQL injection in login",
        "description": "User input reaches a raw query.",
        "vulnerability_type": "sql_injection",
        "severity": "High",
        "cwe_id": "CWE-89",
        "file_path": "app/login.py",
        "line_start": 12,
        "line_end": 14,
        "is_verified": True,
        "critic_verdict": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_sarif_report_maps_findings_to_rules_and_locations():
    findings = [
        _finding(),
        _finding(id="f2", severity="low", line_start=0, line_end=None, cwe_id="CWE-89"),
        _finding(id="f3", file_path=None, severity="medium", vulnerability_type="xss", cwe_id=None),
        _finding(id="f4", critic_verdict=CriticVerdict.REJECTED_FP),
    ]
    sarif = build_sarif_report(SimpleNamespace(id="task-1"), findings)

    assert sarif["version"] == "2.1.0"
    run = sarif["runs"][0]
    assert [r["id"] for r in run["tool"]["driver"]["rules"]] == ["sql_injection", "xss"]
    assert run["tool"]["driver"]["rules"][0]["properties"]["tags"] == ["security", "CWE-89"]
    results = run["results"]
    assert [r["properties"]["finding_id"] for r in results] == ["f1", "f2", "f3"]
    assert [r["level"] for r in results] == ["error", "note", "warning"]
    assert results[0]["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "app/login.py"},
        "region": {"startLine": 12, "endLine": 14},
    }
    assert "region" not in results[1]["locations"][0]["physicalLocation"]
    assert "locations" not in results[2]
