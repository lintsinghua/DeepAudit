import asyncio
import json
import threading
from collections import Counter
from contextlib import asynccontextmanager
from itertools import pairwise
from pathlib import Path
from unittest.mock import AsyncMock
from zipfile import ZipFile

import pytest
from app.api.v1.endpoints import scan
from app.db.base import Base
from app.models.audit import AuditIssue, AuditTask
from app.models.audit_rule import AuditRule, AuditRuleSet
from app.models.project import Project
from app.models.prompt_template import PromptTemplate
from app.models.user import User
from app.services import scanner
from app.services.llm.service import LLMService, OutputLimitError
from app.services.llm.types import FatalLLMError
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'scans.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.fixture
def run_scan(sessions, tmp_path, monkeypatch, public_git_dns):
    @asynccontextmanager
    async def checked_session():
        async with sessions() as db:
            busy = None

            def guard(method):
                async def checked(*args, **kwargs):
                    nonlocal busy
                    if busy is not None:
                        pytest.fail(f"{method.__name__} overlapped {busy} on the same AsyncSession")
                    busy = method.__name__
                    try:
                        await asyncio.sleep(
                            0
                        )  # Expose overlapping calls even with a fast database.
                        return await method(*args, **kwargs)
                    finally:
                        busy = None

                return checked

            for name in ("refresh", "commit", "rollback", "execute", "get", "scalar"):
                setattr(db, name, guard(getattr(db, name)))
            yield db

    async def run(source, files, *, concurrency=3, gap=0, rules=None, fetch=None):
        async with sessions() as db:
            db.add(User(id="owner", email="owner@example.org", hashed_password="unused"))
            db.add(
                Project(
                    id="project",
                    owner_id="owner",
                    name="example",
                    source_type=source,
                    repository_type="github",
                    repository_url="https://github.com/example/repo",
                )
            )
            db.add(
                AuditTask(
                    id="scan",
                    project_id="project",
                    created_by="owner",
                    task_type=source,
                    scan_config=json.dumps(rules or {}),
                )
            )
            await db.commit()
        config = {
            "otherConfig": {
                "llmConcurrency": concurrency,
                "llmGapMs": gap,
                "maxAnalyzeFiles": 0,
                "outputLanguage": "zh-CN",
            },
            "scan_config": rules or {},
        }
        if source == "repository":
            listing = [{"path": name, "url": name} for name in files]
            monkeypatch.setattr(scanner, "get_github_files", AsyncMock(return_value=listing))
            monkeypatch.setattr(
                scanner,
                "fetch_file_content",
                fetch or AsyncMock(side_effect=lambda url, headers: files[url]),
            )
            await scanner.scan_repo_task("scan", checked_session, config)
        else:
            archive = tmp_path / "source.zip"
            with ZipFile(archive, "w") as dest:
                for name, content in files.items():
                    dest.writestr(name, content)
            monkeypatch.setattr(scan, "load_project_zip", AsyncMock(return_value=str(archive)))
            await scan.process_zip_task("scan", str(archive), checked_session, config)
        async with sessions() as db:
            task = await db.get(AuditTask, "scan")
            issues = (
                await db.scalars(select(AuditIssue).where(AuditIssue.task_id == task.id))
            ).all()
            return task, issues

    return run


@pytest.mark.parametrize("source", ["repository", "zip"])
@pytest.mark.parametrize("custom", [False, True])
async def test_parallel_files_persist_exact_results(
    run_scan, sessions, monkeypatch, source, custom
):
    files = {f"{i}.py": f"{i}\npass\n" for i in range(6)}
    files.update({"blank.py": "  \n", "large.py": "界" * 40})
    monkeypatch.setattr(scanner.settings, "MAX_FILE_SIZE_BYTES", 100)
    queries = Counter()
    rules = {}
    if custom:
        rules = {"rule_set_id": "set", "prompt_template_id": "template"}
        async with sessions() as db:
            db.add(
                PromptTemplate(
                    id="template",
                    name="Template",
                    content_zh="审计模板",
                    content_en="Template",
                    created_by="owner",
                )
            )
            db.add(
                AuditRuleSet(
                    id="set",
                    name="Rules",
                    created_by="owner",
                    rules=[
                        AuditRule(name="Enabled", rule_code="A", category="style"),
                        AuditRule(name="Disabled", rule_code="B", category="bug", enabled=False),
                    ],
                )
            )
            await db.commit()

        @event.listens_for(sessions.kw["bind"].sync_engine, "before_cursor_execute")
        def count_queries(conn, cursor, statement, params, context, many):
            for table in ("prompt_templates", "audit_rule_sets", "audit_rules"):
                if f"FROM {table}" in statement:
                    queries[table] += 1

    active = peak = 0
    first_wave = asyncio.Event()

    async def analyze(self, code, language, *, custom_prompt=None, rules=None):
        nonlocal active, peak
        assert language == "python"
        if custom:
            assert custom_prompt == "审计模板" and [r["rule_code"] for r in rules] == ["A"]
        index = int(code.splitlines()[0])
        active += 1
        peak = max(active, peak)
        if active == 3:
            first_wave.set()
        try:
            await asyncio.wait_for(first_wave.wait(), 2)
            await asyncio.sleep(0.005 * (index % 3))
            return {
                "issues": [
                    {"title": f"{index}-{line}", "line": line, "description": "detail"}
                    for line in (1, 2)
                ],
                "quality_score": None if index == 5 else 10 * index,
            }
        finally:
            active -= 1

    monkeypatch.setattr(
        LLMService, "analyze_code_with_custom_prompt" if custom else "analyze_code", analyze
    )
    if custom:
        monkeypatch.setattr(
            LLMService, "analyze_code", AsyncMock(side_effect=AssertionError("missing rules"))
        )
    task, issues = await run_scan(source, files, rules=rules)
    assert peak == 3
    assert (
        task.status,
        task.scanned_files,
        task.total_lines,
        task.issues_count,
        task.quality_score,
    ) == (
        "completed",
        6,
        18,
        12,
        20,
    )
    assert task.total_files == (8 if source == "repository" else 7)
    assert sorted((i.file_path, i.line_number, i.title) for i in issues) == [
        (f"{n}.py", line, f"{n}-{line}") for n in range(6) for line in (1, 2)
    ]
    for issue in issues:
        if source == "repository":
            assert (issue.message, issue.code_snippet) == ("detail", files[issue.file_path])
        else:
            assert (issue.message, issue.description) == (issue.title, "detail")
    if custom:
        assert queries == {"prompt_templates": 1, "audit_rule_sets": 1, "audit_rules": 1}


@pytest.mark.parametrize("source", ["repository", "zip"])
@pytest.mark.parametrize("cancel_via", ["database", "task_control"])
async def test_cancel_discards_in_flight_results(
    run_scan, sessions, monkeypatch, source, cancel_via
):
    started = []
    ready, release = asyncio.Event(), asyncio.Event()

    async def analyze(self, code, language):
        started.append(code)
        if len(started) == 3:
            ready.set()
        await release.wait()
        return {"issues": [{"title": code}]}

    monkeypatch.setattr(LLMService, "analyze_code", analyze)
    scan_task = asyncio.create_task(run_scan(source, {f"{i}.py": str(i) for i in range(20)}))
    try:
        await asyncio.wait_for(ready.wait(), 3)
        if cancel_via == "database":
            async with sessions() as db:
                task = await db.get(AuditTask, "scan")
                task.status = "cancelled"
                await db.commit()
        else:
            scanner.task_control.cancel_task("scan")
    finally:
        release.set()
        task, issues = await asyncio.wait_for(scan_task, 3)
    assert len(started) == 3
    assert (task.scanned_files, task.total_lines, task.issues_count, issues) == (0, 0, 0, [])
    assert task.status == ("cancelled" if cancel_via == "database" else "running")
    assert not scanner.task_control.is_active("scan")


@pytest.mark.parametrize("source", ["repository", "zip"])
@pytest.mark.parametrize("status", [401, 402, 403])
async def test_fatal_error_aborts_siblings_and_keeps_committed_progress(
    run_scan, monkeypatch, source, status
):
    started, cancelled = [], []
    fourth_started = asyncio.Event()

    async def analyze(self, code, language):
        started.append(code)
        if len(started) == 1:
            return {"issues": [{"title": code}], "quality_score": 72}
        if len(started) == 2:
            await fourth_started.wait()  # The first file has been committed.
            raise FatalLLMError(f"HTTP {status}", status_code=status)
        if len(started) == 4:
            fourth_started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.append(code)

    monkeypatch.setattr(LLMService, "analyze_code", analyze)
    task, issues = await asyncio.wait_for(
        run_scan(source, {f"{i}.py": str(i) for i in range(20)}), 3
    )
    assert len(started) == 4 and set(cancelled) == set(started[2:])
    assert (
        task.status,
        task.scanned_files,
        task.total_lines,
        task.issues_count,
        task.quality_score,
    ) == (
        "failed",
        1,
        1,
        1,
        72,
    )
    assert [i.title for i in issues] == [started[0]]
    assert f"HTTP {status}" in json.loads(task.scan_config)["failure"]


async def test_repo_stops_on_fifth_consecutive_failure(run_scan, monkeypatch):
    files = {f"{i}.py": str(i) for i in range(30)}
    fetch = AsyncMock(side_effect=OSError("read failed"))
    analyze = AsyncMock()
    monkeypatch.setattr(LLMService, "analyze_code", analyze)
    task, issues = await run_scan("repository", files, fetch=fetch)
    assert 5 <= fetch.await_count <= 5 + 2  # Two siblings may already be loading.
    analyze.assert_not_awaited()
    assert (task.status, task.scanned_files, task.issues_count, issues) == ("failed", 0, 0, [])
    assert (
        "连续 5 个文件分析失败，最近一次错误为 OSError" == json.loads(task.scan_config)["failure"]
    )


@pytest.mark.parametrize("source", ["repository", "zip"])
async def test_failed_insert_rolls_back_whole_file(run_scan, monkeypatch, source):
    async def analyze(self, code, language):
        issues = [{"title": code}]
        if code == "bad":
            issues.append({"severity": None})  # Violates audit_issues.severity NOT NULL.
        return {"issues": issues, "quality_score": 10 if code == "bad" else 85}

    monkeypatch.setattr(LLMService, "analyze_code", analyze)
    task, issues = await run_scan(source, {"one.py": "one", "bad.py": "bad", "two.py": "two"})
    assert (
        task.status,
        task.scanned_files,
        task.total_lines,
        task.issues_count,
        task.quality_score,
    ) == (
        "failed",
        2,
        2,
        2,
        85,
    )
    assert sorted(i.title for i in issues) == ["one", "two"]
    assert (
        json.loads(task.scan_config)["failure"] == "1 个文件分析失败，最近一次错误为 IntegrityError"
    )


async def test_output_limit_and_success_reset_failure_streak(run_scan, monkeypatch):
    contents = ["error"] * 4 + ["truncated"] + ["error"] * 4 + ["success"] + ["error"] * 4

    async def analyze(code, language):
        if code == "truncated":
            raise OutputLimitError("token limit")
        if code == "error":
            raise ValueError("unavailable")
        return {"issues": [], "quality_score": 0}

    calls = AsyncMock(side_effect=analyze)
    monkeypatch.setattr(LLMService, "analyze_code", calls)
    task, _ = await run_scan(
        "repository", {f"{i}.py": text for i, text in enumerate(contents)}, concurrency=1
    )
    assert calls.await_count == len(contents)
    assert (task.status, task.scanned_files, task.quality_score) == ("failed", 1, 0)
    assert json.loads(task.scan_config)["failure"] == "13 个文件分析失败，最近一次错误为 ValueError"


async def test_cancel_wakes_pacing_wait_and_in_flight_call(run_scan, monkeypatch):
    started, stopped = asyncio.Event(), asyncio.Event()

    async def analyze(code, language):
        started.set()
        try:
            await asyncio.Future()
        finally:
            stopped.set()

    calls = AsyncMock(side_effect=analyze)
    monkeypatch.setattr(LLMService, "analyze_code", calls)
    work = asyncio.create_task(
        run_scan("repository", {f"{i}.py": "pass" for i in range(8)}, gap=60_000)
    )
    try:
        await asyncio.wait_for(started.wait(), 3)
        scanner.task_control.cancel_task("scan")
        task, issues = await asyncio.wait_for(work, 3)
    finally:
        work.cancel()
        await asyncio.gather(work, return_exceptions=True)
    calls.assert_awaited_once()
    assert stopped.is_set() and task.scanned_files == 0 and not issues


@pytest.mark.parametrize("source", ["repository", "zip"])
async def test_start_gap_includes_split_retries_while_other_file_runs(
    run_scan, monkeypatch, source
):
    launches = []
    slow_started, halves_done = asyncio.Event(), asyncio.Event()

    async def analyze(self, code, language):
        launches.append(asyncio.get_running_loop().time())
        if code == "slow":
            slow_started.set()
            await halves_done.wait()
        if code == "left\nright":
            await slow_started.wait()
            raise OutputLimitError("split")
        if code == "right":
            halves_done.set()
        return {"issues": [{"title": code, "line": 1}]}

    monkeypatch.setattr(LLMService, "analyze_code", analyze)
    task, issues = await asyncio.wait_for(
        run_scan(source, {"a.py": "left\nright", "b.py": "slow"}, gap=25), 3
    )
    assert len(launches) == 4
    assert all(b - a >= 0.024 for a, b in pairwise(launches))
    assert (task.status, task.scanned_files, task.total_lines) == ("completed", 2, 3)
    assert sorted((i.title, i.line_number) for i in issues) == [
        ("left", 1),
        ("right", 2),
        ("slow", 1),
    ]


@pytest.mark.parametrize(("configured", "limit"), [(0, 1), (-3, 1), ("bad", 1), (99, 16)])
async def test_worker_limit_also_bounds_content_loading(run_scan, monkeypatch, configured, limit):
    active = peak = 0
    wave = asyncio.Event()

    async def fetch(url, headers):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        if active == limit:
            wave.set()
        try:
            await asyncio.wait_for(wave.wait(), 2)
            await asyncio.sleep(0)
            return "pass"
        finally:
            active -= 1

    monkeypatch.setattr(LLMService, "analyze_code", AsyncMock(return_value={"issues": []}))
    task, _ = await run_scan(
        "repository",
        {f"{i}.py": "pass" for i in range(18)},
        concurrency=configured,
        gap=-1,
        fetch=fetch,
    )
    assert peak == limit and task.scanned_files == 18


async def test_zip_reads_overlap_off_the_event_loop(run_scan, monkeypatch):
    files = {f"{i}.py": "pass" for i in range(3)}
    readers = threading.Barrier(3, timeout=2)
    read_text = Path.read_text

    def read(path, *args, **kwargs):
        if path.name in files:
            readers.wait()
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(LLMService, "analyze_code", AsyncMock(return_value={"issues": []}))
    task, _ = await run_scan("zip", files)
    assert (task.status, task.scanned_files) == ("completed", 3)
