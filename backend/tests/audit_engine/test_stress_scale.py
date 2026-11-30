"""Large-repository scale benchmark (5,000+ files) and concurrent multi-task isolation tests (M6)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from app.services.audit_engine import AuditPipelineConfig, run_standalone_audit
from app.services.audit_engine.agents import orchestrator
from app.services.audit_engine.agents.slicer import RiskWeightedSlicer
from app.services.audit_engine.intelligence import CodeIndex
from app.services.audit_engine.runtime import TaskEventBus
from app.services.audit_engine.sast.normalizer import make_signal
from app.services.llm import LLMConfig, LLMProvider, LLMService


def _generate_large_multilang_repo(root: Path, total_files: int = 5000) -> None:
    """Create a realistic 5,000-file multi-language repository spanning 6 languages."""
    templates = [
        (
            "py",
            "def handle_{i}(req):\n    return helper_{i}(req)\n\ndef helper_{i}(val):\n    return str(val)\n",
        ),
        (
            "ts",
            "export function route_{i}(input: string): string {{\n  return transform_{i}(input);\n}}\nfunction transform_{i}(v: string): string {{ return v.trim(); }}\n",
        ),
        (
            "go",
            "package pkg{mod}\nfunc Handler{i}(s string) string {{\n\treturn helper{i}(s)\n}}\nfunc helper{i}(s string) string {{ return s }}\n",
        ),
        (
            "java",
            "package pkg{mod};\npublic class Service{i} {{\n  public String run{i}(String x) {{ return x; }}\n}}\n",
        ),
        (
            "php",
            "<?php\nfunction action_{i}($v) {{ return trim($v); }}\n",
        ),
        (
            "cpp",
            "int parse_{i}(int n) {{ return n + 1; }}\n",
        ),
    ]
    modules = 50
    for m in range(modules):
        (root / f"pkg_{m:02d}").mkdir(parents=True, exist_ok=True)
    for i in range(total_files):
        ext, body = templates[i % len(templates)]
        mod = i % modules
        target = root / f"pkg_{mod:02d}" / f"component_{i // (2 * modules):02d}" / f"file_{i:04d}.{ext}"
        target.parent.mkdir(exist_ok=True)
        target.write_text(body.format(i=i, mod=mod), encoding="utf-8")

    # Seed a high-risk entrypoint file to verify risk ranking & slicing
    (root / "pkg_00" / "routes.py").write_text(
        "from flask import Flask, request\n"
        "import sqlite3\n"
        "app = Flask(__name__)\n"
        "@app.route('/search')\n"
        "def search_items():\n"
        "    q = request.args.get('q', '')\n"
        "    conn = sqlite3.connect(':memory:')\n"
        "    return conn.execute(f'SELECT * FROM items WHERE name = \"{q}\"').fetchall()\n",
        encoding="utf-8",
    )


def test_5000_file_multilang_index_and_slicing_scale(tmp_path):
    repo = tmp_path / "mega_repo"
    repo.mkdir()
    _generate_large_multilang_repo(repo, total_files=5000)

    db_path = tmp_path / "mega.sqlite"
    t0 = time.perf_counter()
    with CodeIndex(repo, db_path) as index:
        stats = index.build()
        build_s = time.perf_counter() - t0

        assert stats.total_files >= 5000
        assert len(stats.languages) == 6
        assert build_s < 30.0, f"5,000-file indexing too slow: {build_s:.2f}s"

        t_fts = time.perf_counter()
        hits = index.fts_search("search_items", limit=10)
        fts_ms = (time.perf_counter() - t_fts) * 1000
        assert any("routes.py" in h.file_path for h in hits)
        assert fts_ms < 200.0, f"FTS5 lookup too slow: {fts_ms:.2f}ms"
        print(f"\n[M6 Scale] 5,000 files indexed in {build_s:.2f}s | FTS5 lookup {fts_ms:.2f}ms")

        files = index.file_paths()
        signals = [make_signal("semgrep", "review", path, 1, 1, "Review input handling", "medium") for path in files]
        slices = RiskWeightedSlicer().plan(index, signals)
        assert len(files) == 5001 and len(slices) <= 10 * 50 + 1
        assert all(s.status == "pending" and len(s.target_files) <= 10 and len(s.signal_ids) <= 30 for s in slices)
        assert all(len({p.split("/")[0] for p in s.target_files}) == 1 for s in slices)
        assert sorted(p for s in slices for p in s.target_files) == sorted(files)
        assert sorted(key for s in slices for key in s.signal_ids) == sorted(s.signal_id for s in signals)
        assert len({s.slice_id for s in slices}) == len(slices)


class _IsolatedScriptedLLM(LLMService):
    def __init__(self, label: str):
        super().__init__()
        self._config = LLMConfig(LLMProvider.OPENAI, "unused", "gpt-4", max_tokens=256)
        self.label = label

    async def chat_completion_stream(self, messages, **options):
        system = messages[0]["content"]
        task = json.loads(messages[1]["content"])
        if "Map the external entrypoints" in system:
            calls = [
                {
                    "id": f"arch-{self.label}",
                    "type": "function",
                    "function": {
                        "name": "submit_artifact",
                        "arguments": json.dumps(
                            {
                                "artifact_type": "architecture_plan",
                                "payload": {
                                    "slices": [
                                        {
                                            "slice_id": f"slice-{self.label}",
                                            "slice_type": "entrypoint_module",
                                            "title": f"Entrypoints {self.label}",
                                            "priority": "P0",
                                            "target_files": [f"{self.label}.py"],
                                            "entry_points": [f"{self.label}.py:1 handle_{self.label}"],
                                        }
                                    ],
                                    "defense_primitives": [
                                        {
                                            "id": f"def-{self.label}",
                                            "name": f"Guard {self.label}",
                                            "category": "validation",
                                            "file_path": f"{self.label}.py",
                                            "line_start": 1,
                                            "scope": f"handle_{self.label}",
                                            "description": f"Only belongs to {self.label}",
                                            "confidence": 1.0,
                                        }
                                    ],
                                    "taint_spec": {},
                                    "entry_points": [f"{self.label}.py:1 handle_{self.label}"],
                                    "summary": f"Plan for {self.label}",
                                },
                            }
                        ),
                    },
                }
            ]
        else:
            calls = [
                {
                    "id": f"hunt-{self.label}",
                    "type": "function",
                    "function": {
                        "name": "complete_slice",
                        "arguments": json.dumps(
                            {
                                "slice_id": task["slice"]["slice_id"],
                                "summary": f"Clean review for {self.label}",
                                "triaged_signals": [],
                            }
                        ),
                    },
                }
            ]
        await asyncio.sleep(0.02)
        yield {
            "type": "done",
            "content": "",
            "finish_reason": "tool_calls",
            "tool_calls": calls,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost_usd": 0.001},
        }


async def test_three_concurrent_orchestrators_zero_cross_task_leakage(tmp_path):
    labels = ("alpha", "beta", "gamma")
    repos = {}
    for label in labels:
        repo = tmp_path / label
        repo.mkdir()
        (repo / f"{label}.py").write_text(
            f"def handle_{label}(x):\n    return int(x)\n", encoding="utf-8"
        )
        repos[label] = repo

    events_by_task: dict[str, list[str]] = {label: [] for label in labels}

    async def run_one(label: str):
        task_id = f"task-{label}"

        async def sink(ev):
            events_by_task[label].append(ev.task_id)

        bus = TaskEventBus(task_id, sink=sink)
        return await run_standalone_audit(
            AuditPipelineConfig(
                project_root=repos[label],
                task_id=task_id,
                use_sandbox=False,
                enable_verifier=False,
                max_concurrency=2,
            ),
            _IsolatedScriptedLLM(label),
            event_bus=bus,
        )

    results = await asyncio.gather(*(run_one(label) for label in labels))
    for label, res in zip(labels, results, strict=True):
        assert res.task_id == f"task-{label}"
        assert res.status == "completed"
        assert res.coverage.slices_completed == 1
        # Verify zero cross-task contamination in Blackboard notes, slices, and event bus
        defenses = res.blackboard_notes["defense_primitives"]
        assert set(defenses.keys()) == {f"def-{label}"}
        assert all(s.target_files == [f"{label}.py"] for s in res.slices)
        assert events_by_task[label] and set(events_by_task[label]) == {f"task-{label}"}
