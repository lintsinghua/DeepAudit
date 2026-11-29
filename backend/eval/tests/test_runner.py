"""Exercise the CLI/worker boundary without a model account or running services."""

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from eval import runner
from eval.runner import main
from eval.schema import RunConfig, SuiteReport
from eval.suites.registry import load_golden_suite, load_openssf_cve_dir, load_owasp_benchmark_dir


def make_suite(tmp_path):
    (tmp_path / "snapshot").mkdir()
    (tmp_path / "snapshot/example.py").write_text("def greeting():\n    return 'hello'\n")
    case = {
        "case_id": "private-label",
        "name": "blind review",
        "language": "python",
        "repo_path": "snapshot",
        "source_benchmark": "golden_v1",
        "is_negative_control": True,
        "expected_findings": [],
    }
    (tmp_path / "manifest.json").write_text(
        json.dumps({"suite_name": "golden_v1", "cases": [case]})
    )
    return case


def test_manifest_resolution_duplicates_and_missing_external_labels(tmp_path):
    data = make_suite(tmp_path)
    assert load_golden_suite(tmp_path)[0].repo_path == str(tmp_path / "snapshot")
    (tmp_path / "manifest.json").write_text(
        json.dumps({"suite_name": "golden_v1", "cases": [data, data]})
    )
    with pytest.raises(ValidationError, match="Duplicate case_id"):
        load_golden_suite(tmp_path)
    with pytest.raises(FileNotFoundError, match="eval-manifest.json"):
        load_openssf_cve_dir(tmp_path / "external")


@pytest.mark.parametrize(
    ("folder", "ext"), [("src/main/java/testcases", ".java"), ("testcode", ".py")]
)
def test_owasp_official_csv_positive_and_negative(tmp_path, folder, ext):
    sources = tmp_path / folder
    sources.mkdir(parents=True)
    for name in ("BenchmarkTest00001", "BenchmarkTest00002"):
        (sources / (name + ext)).touch()
    (tmp_path / "expectedresults-1.2.csv").write_text(
        "# test name, category, real vulnerability, cwe, version\n"
        "BenchmarkTest00001,sqli,true,89\nBenchmarkTest00002,sqli,false,89\n"
    )
    pos, neg = load_owasp_benchmark_dir(tmp_path)
    assert (
        Path(pos.repo_path).is_file()
        and pos.expected_findings[0].file_path == Path(pos.repo_path).name
    )
    assert pos.expected_findings[0].cwe_id == "CWE-89"
    assert (
        neg.is_negative_control
        and neg.expected_findings == []
        and neg.forbidden_cwe_or_types == ["CWE-89"]
    )


async def test_v2_placeholder_and_unknown_subset(tmp_path, monkeypatch):
    make_suite(tmp_path)

    def missing(name):
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr(runner, "import_module", missing)
    output = tmp_path / "m3.json"
    args = ["--engine", "v2", "--external-suite", str(tmp_path), "--output", str(output)]
    assert await main([*args, "--cases", "private-label"]) == 1
    report = SuiteReport.model_validate_json(output.read_bytes())
    assert report.cases[0].status == "not_implemented" and report.summary["micro_f1"] is None
    assert "Milestone 3" in output.with_suffix(".md").read_text()
    with pytest.raises(SystemExit) as exc:
        await main([*args, "--cases", "unknown"])
    assert exc.value.code == 2


async def test_v2_handoff_and_saved_baseline_comparison(tmp_path, monkeypatch):
    make_suite(tmp_path)

    async def standalone(*, project_root, config, verification_level):
        assert Path(project_root) == tmp_path / "snapshot"
        assert "expected_findings" not in config and verification_level == "static"
        return {
            "findings": [{"title": "Dismissed", "critic_verdict": "rejected_fp"}],
            "usage": {
                "tokens_prompt": 10,
                "tokens_completion": 3,
                "tokens_total": 13,
                "cost_usd": 0.02,
            },
        }

    monkeypatch.setattr(
        runner, "import_module", lambda name: SimpleNamespace(run_standalone_audit=standalone)
    )
    args = ["--engine", "v2", "--external-suite", str(tmp_path), "--cases", "private-label"]
    old, new = tmp_path / "old.json", tmp_path / "new.json"
    assert await main([*args, "--output", str(old)]) == 0
    assert await main([*args, "--output", str(new), "--compare", str(old)]) == 0
    result = SuiteReport.model_validate_json(new.read_bytes()).cases[0]
    assert (result.tp, result.fp, result.critic_rejected_count, result.tokens_total) == (
        0,
        0,
        1,
        13,
    )
    assert (
        "| Total cost (USD) | 0.020000 | 0.020000 | +0.000000 |"
        in new.with_suffix(".md").read_text()
    )


async def test_timeout_preserves_completed_usage_and_marks_case_unscored(tmp_path, monkeypatch):
    make_suite(tmp_path)

    async def waiting(root, config, usage):
        usage.tokens_prompt, usage.tokens_total = 12, 12
        usage.cost_usd = None
        await asyncio.Event().wait()

    monkeypatch.setattr(runner, "run_v1_case", waiting)
    output = tmp_path / "timed.json"
    assert (
        await main(
            [
                "--engine",
                "v1",
                "--external-suite",
                str(tmp_path),
                "--timeout",
                "0.03",
                "--output",
                str(output),
            ]
        )
        == 1
    )
    report = SuiteReport.model_validate_json(output.read_bytes())
    assert report.cases[0].status == "timeout" and report.summary["total_tokens"] == 12
    assert report.summary["patched_fp_rate"] is report.summary["total_cost_usd"] is None


async def test_v1_local_transport_all_agents_and_metering(tmp_path, monkeypatch):
    make_suite(tmp_path)
    record = {
        "title": "Review item",
        "file_path": "example.py",
        "vulnerability_type": "xss",
        "severity": "low",
        "line_start": 1,
        "line_end": 2,
    }

    def action(name, arguments):
        return f"Action: {name}\nAction Input: {json.dumps(arguments)}"

    def dispatch(role):
        return action("dispatch_agent", {"agent": role, "task": "Inspect source evidence."})

    responses = [
        dispatch("recon"),
        'Final Answer: {"high_risk_areas": [], "entry_points": []}',
        dispatch("analysis"),
        action("read_file", {"file_path": "example.py"}),
        "Final Answer: " + json.dumps({"findings": [record]}),
        dispatch("verification"),
        action("read_file", {"file_path": "example.py"}),
        "Final Answer: "
        + json.dumps({"findings": [{**record, "verdict": "false_positive", "confidence": 0}]}),
        action("finish", {"findings": []}),
    ]
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body))
            index = min(len(requests), len(responses)) - 1
            content = json.dumps(
                {
                    "id": f"call-{index}",
                    "object": "chat.completion",
                    "model": body["model"],
                    "created": 1,
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": responses[index]},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 8,
                        "completion_tokens": 2,
                        "total_tokens": 10,
                        "prompt_tokens_details": {"cached_tokens": 3},
                        "cost": 0.001,
                    },
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args):
            pass

    output = tmp_path / "v1.json"
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}/api/v1"
        monkeypatch.setenv("MODEL_ALLOWED_ENDPOINTS", base)
        monkeypatch.setenv("EVAL_TEST_KEY", "local-test-key")
        monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://local@127.0.0.1:1/unavailable")
        monkeypatch.setenv("DOCKER_HOST", f"unix://{tmp_path}/missing.sock")
        try:
            code = await main(
                [
                    "--engine",
                    "v1",
                    "--skip-rag",
                    "--external-suite",
                    str(tmp_path),
                    "--base-url",
                    base,
                    "--api-key-env",
                    "EVAL_TEST_KEY",
                    "--output",
                    str(output),
                ]
            )
        finally:
            server.shutdown()
            worker.join()
    report = SuiteReport.model_validate_json(output.read_bytes())
    result = report.cases[0]
    assert code == 0, result.error
    assert len(requests) == len(responses)
    assert all(
        path == "/api/v1/chat/completions"
        and body["model"] == RunConfig().model
        and body["reasoning"] == {"effort": "max"}
        for path, body in requests
    )
    assert all("private-label" not in json.dumps(body["messages"]) for _, body in requests)
    assert (result.fp, result.patched_fp, result.critic_rejected_count) == (1, 1, 0)
    assert (
        result.tokens_prompt,
        result.tokens_completion,
        result.tokens_cached,
        result.tokens_total,
    ) == (72, 18, 27, 90)
    assert result.cost_usd == pytest.approx(0.009)
