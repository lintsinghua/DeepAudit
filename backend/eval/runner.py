"""Run from the checkout with PYTHONPATH=backend python -m eval.runner --help."""

import argparse
import asyncio
import json
import os
import secrets
import shutil
import signal
import sys
import tempfile
import time
from contextlib import suppress
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from uuid import uuid4

from .schema import ActualFinding, CaseMetrics, EvalCase, RunConfig, SuiteReport, Usage
from .scorer import render_json_report, render_markdown_report, score_case, summarize_cases
from .suites.registry import EXTERNAL_SUITES, FIXTURES_DIR, load_golden_suite


async def run_v1_case(root: Path, config: RunConfig, usage: Usage) -> list[ActualFinding]:
    """Run one v1 agent tree with isolated registries, callbacks and a hard cancellation boundary."""
    from dotenv import dotenv_values

    env = {k: v for k, v in dotenv_values(Path.cwd() / ".env").items() if v is not None}
    env.update(os.environ)
    if not env.get(config.api_key_env):
        raise ValueError(f"Set {config.api_key_env} to run the v1 baseline")
    # The standalone worker has no web sessions. Use the application's normal
    # Settings inputs and retain any operator-supplied endpoint allowlist.
    env["SECRET_KEY"] = secrets.token_urlsafe(48)
    if not env.get("MODEL_ALLOWED_ENDPOINTS"):
        env["MODEL_ALLOWED_ENDPOINTS"] = RunConfig().base_url
    backend = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join([backend, env.get("PYTHONPATH", "")])
    env.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

    with tempfile.TemporaryDirectory(prefix="deepaudit-eval-") as tmp:
        state = Path(tmp) / "result.json"
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "eval.v1",
            str(root),
            str(state),
            cwd=tmp,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=sys.stderr,
        )
        try:
            await proc.communicate(config.model_dump_json().encode())
        finally:
            if proc.returncode is None:
                # Let asyncio unwind a running static tool and release its resources first.
                if os.name == "posix":
                    with suppress(ProcessLookupError, TimeoutError):
                        proc.send_signal(signal.SIGINT)
                        await asyncio.wait_for(proc.wait(), timeout=min(1, config.timeout * 0.05))
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        proc.kill()
                await proc.wait()
            if state.is_file():
                data = json.loads(state.read_bytes())
                measured = Usage.model_validate(data["usage"])
                for field in Usage.model_fields:
                    setattr(usage, field, getattr(measured, field))
        if not state.is_file():
            raise RuntimeError(f"v1 worker exited with status {proc.returncode} before reporting")
        if data.get("error") or proc.returncode or "findings" not in data:
            raise RuntimeError(
                data.get("error") or f"Incomplete v1 worker result (exit {proc.returncode})"
            )
        return [ActualFinding.model_validate(item) for item in data["findings"]]


async def run_v2_case(root: Path, config: RunConfig, usage: Usage) -> list[ActualFinding]:
    """Load the v2 adapter only for a v2 scorecard. Keep benchmark labels outside the engine."""
    module = "eval.v2"
    if __name__ == "__main__":
        # A standalone eval process has no web sessions. Keep the deployment's configured
        # signing key when present, and satisfy the normal settings loader in a bare checkout.
        from dotenv import dotenv_values

        if not os.environ.get("SECRET_KEY") and not dotenv_values(".env").get("SECRET_KEY"):
            os.environ["SECRET_KEY"] = secrets.token_urlsafe(48)
        os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    try:
        pipeline = import_module(module)
    except ModuleNotFoundError as error:
        if error.name != module:
            raise
        raise NotImplementedError("This installation is missing the Milestone 3 v2 eval adapter") from error
    measured = None
    try:
        result = await pipeline.run_standalone_audit(
            project_root=str(root), config=config.model_dump(), verification_level="static"
        )
        measured = Usage.model_validate(result["usage"])
    except (Exception, asyncio.CancelledError) as exc:
        measured = getattr(exc, "eval_usage", None)
        raise
    finally:
        if measured is not None:
            for field in Usage.model_fields:
                setattr(usage, field, getattr(measured, field))
    return [ActualFinding.model_validate(item) for item in result["findings"]]


async def evaluate_case(case: EvalCase, engine: str, config: RunConfig) -> CaseMetrics:
    start = time.monotonic()
    usage = Usage(cost_usd=0)
    metrics = CaseMetrics(
        case_id=case.case_id, engine=engine, patched_fp_eligible=case.patched_fp_eligible
    )
    run = {"v1": run_v1_case, "v2": run_v2_case}[engine]
    try:
        async with asyncio.timeout(config.timeout):
            with tempfile.TemporaryDirectory(prefix="deepaudit-source-") as tmp:
                root = Path(case.repo_path)
                if root.is_file() and case.source_benchmark == "owasp_benchmark":
                    # Each upstream CSV row labels one test. Keep neighboring rows and labels out of view.
                    shutil.copyfile(root, Path(tmp) / root.name)
                    root = Path(tmp)
                if not root.is_dir():
                    raise FileNotFoundError(f"Missing source snapshot: {root}")
                actual = await run(root.resolve(), config, usage)
                metrics = score_case(
                    case.model_copy(update={"repo_path": str(root.resolve())}), actual, engine
                )
    except TimeoutError:
        metrics.status, metrics.error = "timeout", f"Exceeded the {config.timeout:g}s case timeout"
    except NotImplementedError as error:
        metrics.status, metrics.error = "not_implemented", str(error)
    except Exception as error:
        metrics.status, metrics.error = "error", str(error)
    return metrics.model_copy(
        update={**usage.model_dump(), "duration_seconds": time.monotonic() - start}
    )


def _parser() -> argparse.ArgumentParser:
    defaults = RunConfig()
    parser = argparse.ArgumentParser(
        description="Evaluate local source snapshots against whitebox audit labels."
    )
    parser.add_argument("--suite", choices=["golden_v1", *EXTERNAL_SUITES], default="golden_v1")
    parser.add_argument(
        "--external-suite",
        type=Path,
        metavar="DIR",
        help="Local benchmark checkout or manifest directory for --suite",
    )
    parser.add_argument("--cases", help="Comma-separated case IDs")
    parser.add_argument("--engine", choices=["v1", "v2"], default="v1")
    parser.add_argument(
        "--skip-rag", action="store_true", help="Skip RAG indexing (the offline v1 default)"
    )
    parser.add_argument(
        "--base-url",
        default=defaults.base_url,
        help="OpenAI-compatible endpoint. Configure custom URLs in MODEL_ALLOWED_ENDPOINTS.",
    )
    parser.add_argument("--model", default=defaults.model)
    parser.add_argument("--reasoning-effort", default=defaults.reasoning_effort)
    parser.add_argument("--api-key-env", default=defaults.api_key_env)
    parser.add_argument(
        "--timeout", type=float, default=defaults.timeout, help="Per-case deadline in seconds"
    )
    parser.add_argument(
        "--output", type=Path, default=Path("eval-report.json"), help="JSON output with sibling .md"
    )
    parser.add_argument("--compare", type=Path, metavar="BASELINE_JSON")
    return parser


async def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        config = RunConfig(
            base_url=args.base_url,
            model=args.model,
            reasoning_effort=args.reasoning_effort,
            api_key_env=args.api_key_env,
            timeout=args.timeout,
            skip_rag=args.skip_rag or args.engine == "v1",
        )
        if args.suite == "golden_v1":
            cases = load_golden_suite(args.external_suite or FIXTURES_DIR)
        elif args.external_suite:
            cases = EXTERNAL_SUITES[args.suite](args.external_suite)
        else:
            raise ValueError(f"--suite {args.suite} requires --external-suite DIR")
        if args.cases is not None:
            selected = {name.strip() for name in args.cases.split(",") if name.strip()}
            unknown = selected - {case.case_id for case in cases}
            if not selected or unknown:
                raise ValueError(
                    f"Empty or unknown case selection: {', '.join(sorted(unknown)) or args.cases}"
                )
            cases = [case for case in cases if case.case_id in selected]
        baseline = (
            SuiteReport.model_validate_json(args.compare.read_bytes()) if args.compare else None
        )
        markdown_path = args.output.with_suffix(".md")
        destinations = {p.resolve() for p in (args.output, markdown_path)}
        if len(destinations) != 2 or (args.compare and args.compare.resolve() in destinations):
            raise ValueError(
                "Select distinct paths for the output reports and the comparison baseline"
            )
        if any(path.is_dir() for path in destinations):
            raise ValueError("The report output paths must name files")
        args.output.parent.mkdir(parents=True, exist_ok=True)
    except (ValueError, OSError) as error:
        parser.error(str(error))

    timestamp = datetime.now(UTC)
    results = []
    for case in cases:
        result = await evaluate_case(case, args.engine, config)
        results.append(result)
        print(
            f"{case.case_id}  {result.status}  {result.duration_seconds:.2f}s",
            file=sys.stderr,
            flush=True,
        )
    report = SuiteReport(
        run_id=uuid4().hex,
        engine=args.engine,
        model=config.model,
        reasoning_effort=config.reasoning_effort,
        suite_name=args.suite,
        timestamp=timestamp,
        cases=results,
        summary=summarize_cases(results),
    )
    markdown = render_markdown_report(report, baseline)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as staging:
        json_tmp, md_tmp = Path(staging) / "report.json", Path(staging) / "report.md"
        json_tmp.write_text(render_json_report(report), encoding="utf-8")
        md_tmp.write_text(markdown, encoding="utf-8")
        md_tmp.replace(markdown_path)
        json_tmp.replace(args.output)
    print(markdown, end="")
    return int(any(c.status != "ok" for c in results))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
