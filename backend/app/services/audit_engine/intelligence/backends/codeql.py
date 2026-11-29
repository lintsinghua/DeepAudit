"""Optional CodeQL database, model pack, and SARIF path support."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from urllib.parse import unquote, urlsplit

import regex

from ...blackboard.models import SastSignal
from ...sandbox import SandboxProtocol
from ...sast.normalizer import _sarif_path, normalize_sarif
from ...sast.runner import check_result
from ._codeql_models import LANGUAGE_IDS, MODEL_PACK, compile_mad_extension_pack, pack_language
from .base import (
    FlowStep,
    ProjectTaintSpec,
    TaintBackend,
    TaintBackendResult,
    TaintFlowPath,
    flow_step,
    language_name,
)

_ROOT = "/work/.codeql"
_DATABASES = ".codeql/databases.json"
_SARIF = ".codeql/results.sarif"
_EMPTY_REPORT = '{"version":"2.1.0","runs":[]}'
_COMPILED = {"cpp", "csharp", "java-kotlin", "go"}


def _indexed(entry: dict, table: list) -> dict:
    if "index" not in entry:
        return entry
    index = entry["index"]
    if not isinstance(index, int) or not 0 <= index < len(table):
        raise ValueError("Invalid SARIF index")
    return {**table[index], **entry}


def _step(loc: dict, run: dict) -> FlowStep:
    physical = loc["physicalLocation"]
    uri = _sarif_path(physical["artifactLocation"], run)
    if uri.startswith("file:"):
        parsed = urlsplit(uri)
        if parsed.netloc not in {"", "localhost"}:
            raise ValueError("Non-local artifact URI")
        uri = unquote(parsed.path)
    elif re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", uri):
        raise ValueError("Expected a workspace artifact URI")
    region = physical["region"]
    line = region["startLine"]
    code = region.get("snippet", {}).get("text", "")
    if not code and (context := physical.get("contextRegion")):
        lines = context.get("snippet", {}).get("text", "").splitlines()
        offset = line - context.get("startLine", line)
        if 0 <= offset < len(lines):
            code = "\n".join(lines[offset : offset + region.get("endLine", line) - line + 1])
    logical = loc.get("logicalLocations", [])
    symbol = _indexed(logical[0], run.get("logicalLocations", [])) if logical else {}
    label = (
        symbol.get("fullyQualifiedName") or symbol.get("name") or loc.get("message", {}).get("text")
    )
    return flow_step(uri, line, label or code, code)


def _rule(item: dict, tool: dict, by_id: dict) -> dict:
    # SARIF may reference a descriptor by ID or by index within a query pack.
    reference = item.get("rule", {})
    rule_id = item.get("ruleId") or reference.get("id")
    if rule_id in by_id:
        return by_id[rule_id]
    component = tool["driver"]
    if "index" in reference.get("toolComponent", {}):
        component = _indexed(reference["toolComponent"], tool.get("extensions", []))
    index = reference.get("index", item.get("ruleIndex"))
    if index is not None:
        return _indexed({"index": index}, component.get("rules", []))
    return {"id": rule_id or component["name"]}


def _sarif_paths(report: dict, warnings: list[str]) -> Iterator[tuple[list[FlowStep], SastSignal]]:
    if report.get("version") != "2.1.0" or not isinstance(report.get("runs"), list):
        raise ValueError("Expected a SARIF 2.1.0 report with runs")
    for run in report["runs"]:
        tool = run["tool"]
        by_id = {
            r["id"]: r
            for c in [tool["driver"], *tool.get("extensions", [])]
            for r in c.get("rules", [])
        }
        shared_locations = run.get("threadFlowLocations", [])
        skipped = 0
        for item in run.get("results", []):
            if not item.get("codeFlows"):
                continue
            rule = _rule(item, tool, by_id)
            signal_tool = {"driver": {"name": "codeql", "rules": [rule]}}
            for code_flow in item.get("codeFlows", []):
                for thread in code_flow.get("threadFlows", []):
                    try:
                        locations = [
                            _indexed(loc, shared_locations)["location"]
                            for loc in thread["locations"]
                        ]
                        steps = [_step(loc, run) for loc in locations]
                        if len(steps) < 2:
                            raise ValueError("Missing thread flow endpoint")
                    except (KeyError, IndexError, TypeError, ValueError):
                        skipped += 1
                        continue
                    # Reuse the baseline signal normalizer at the actual sink. The
                    # primary alert location can point to a different statement.
                    finding = {
                        **item,
                        "ruleId": rule["id"],
                        "ruleIndex": 0,
                        "locations": [locations[-1]],
                    }
                    signal_run = {**run, "tool": signal_tool, "results": [finding]}
                    (signal,) = normalize_sarif({"runs": [signal_run]})
                    if not signal.snippet:
                        signal.snippet = steps[-1]["code"]
                    yield steps, signal
        if skipped:
            warnings.append(f"Skipped {skipped} incomplete or unlocated CodeQL thread flow(s).")


class CodeQLBackend(TaintBackend):
    name = "codeql"
    binaries = ("codeql",)
    license_notice = (
        "The GitHub CodeQL CLI license permits qualifying open-source analysis and academic "
        "research free of charge. Private commercial repositories require a GitHub Advanced "
        "Security license with Code Security entitlement. "
        "https://github.com/github/codeql-cli-binaries/blob/main/LICENSE.md"
    )

    async def build(
        self,
        sandbox: SandboxProtocol,
        languages: list[str],
        timeout: float = 300.0,
    ) -> TaintBackendResult:
        async def create(result: TaintBackendResult) -> None:
            await sandbox.write_work_file(_DATABASES, "[]")
            await sandbox.write_work_file(_SARIF, _EMPTY_REPORT)
            names = {language_name(lang) for lang in languages}
            ids = sorted({LANGUAGE_IDS[name] for name in names if name in LANGUAGE_IDS})
            if unsupported := names - LANGUAGE_IDS.keys():
                result.warnings.append(
                    f"No CodeQL extractor configured for {', '.join(sorted(unsupported))}."
                )
            if not ids:
                result.warnings.append("No supported CodeQL database languages were detected.")
            if "kotlin" in names:
                result.warnings.append("CodeQL no-build Java extraction excludes Kotlin source.")
            ready = []
            for lang in ids:
                cmd = [
                    "codeql",
                    "database",
                    "create",
                    f"{_ROOT}/db_{lang}",
                    f"--language={lang}",
                    "--source-root=/workspace",
                    "--overwrite",
                ]
                options = ["--build-mode=none"] if lang in _COMPILED else []
                run = await sandbox.exec(cmd + options, workdir=_ROOT, timeout=timeout)
                diagnostic = "\n".join((run.stderr, run.stdout)).strip()
                if (
                    options
                    and run.exit_code
                    and not run.timed_out
                    and re.search(r"build[- ]mode", diagnostic, re.I)
                    and re.search(
                        r"support|unrecogni[sz]ed|unknown|unmatched|invalid", diagnostic, re.I
                    )
                ):
                    fallback = (
                        "Retrying Go with untraced source extraction."
                        if lang == "go"
                        else f"Skipping the {lang} database."
                    )
                    result.warnings.append(
                        f"CodeQL rejected --build-mode=none. {fallback} {diagnostic[:1000]}"
                    )
                    if lang != "go":
                        continue
                    # Go's extractor also supports untraced source extraction with an
                    # explicit no-op dependency installation command.
                    run = await sandbox.exec(
                        cmd,
                        workdir=_ROOT,
                        timeout=timeout,
                        env={
                            "CODEQL_EXTRACTOR_GO_BUILD_TRACING": "off",
                            "CODEQL_EXTRACTOR_GO_BUILD_COMMAND": "true",
                            "GOPROXY": "off",
                            "GOSUMDB": "off",
                            "GOTOOLCHAIN": "local",
                        },
                    )
                try:
                    check_result(f"CodeQL {lang} database create", run)
                except RuntimeError as exc:
                    result.errors.append(f"{lang}: {exc}")
                    continue
                ready.append(lang)
                await sandbox.write_work_file(_DATABASES, json.dumps(ready))
                result.built = True

        return await self._run(sandbox, timeout, create)

    async def run_taint_analysis(
        self,
        sandbox: SandboxProtocol,
        spec: ProjectTaintSpec | None = None,
        timeout: float = 180.0,
    ) -> TaintBackendResult:
        async def analyze(result: TaintBackendResult) -> None:
            try:
                databases = json.loads(await sandbox.read_work_file(_DATABASES))
            except FileNotFoundError:
                databases = []
            if not databases:
                result.warnings.append("Build a CodeQL database before running taint analysis.")
                return
            if not isinstance(databases, list) or any(
                lang not in LANGUAGE_IDS.values() for lang in databases
            ):
                raise ValueError("Invalid CodeQL database manifest")
            result.built = True
            await sandbox.write_work_file(_SARIF, _EMPTY_REPORT)
            flags = []
            if spec is not None:
                files = compile_mad_extension_pack(spec, databases, warnings=result.warnings)
                for name, content in files.items():
                    await sandbox.write_work_file(f".codeql/mad_pack/{name}", content)
                flags = ["--additional-packs", f"{_ROOT}/mad_pack", "--model-packs", MODEL_PACK]
            runs = []
            try:
                for lang in databases:
                    family = pack_language(lang)
                    suite = f"codeql/{family}-queries:codeql-suites/{family}-security-extended.qls"
                    cmd = [
                        "codeql",
                        "database",
                        "analyze",
                        f"{_ROOT}/db_{lang}",
                        suite,
                        "--format=sarif-latest",
                        f"--output=/work/{_SARIF}",
                        "--sarif-add-snippets",
                        "--rerun",
                        "--no-download",
                        *flags,
                    ]
                    # A successful exit without a new report must not reuse the previous language.
                    await sandbox.write_work_file(_SARIF, "")
                    run = await sandbox.exec(cmd, workdir=_ROOT, timeout=timeout)
                    try:
                        check_result(f"CodeQL {lang} analysis", run)
                        report = json.loads(await sandbox.read_work_file(_SARIF))
                        paths = list(_sarif_paths(report, result.warnings))
                        for steps, signal in paths:
                            result.add_path(steps, signal)
                        runs.extend(report["runs"])
                    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
                        result.errors.append(f"{lang}: {exc}")
            finally:
                # Each CLI invocation writes the same output file. Publish only
                # completed reports together, including after a failed language or retry.
                await sandbox.write_work_file(
                    _SARIF, json.dumps({"version": "2.1.0", "runs": runs})
                )

        return await self._run(sandbox, timeout, analyze)

    async def query_flows(
        self,
        sandbox: SandboxProtocol,
        source_pattern: str,
        sink_pattern: str,
        sanitizer_pattern: str | None = None,
        max_flows: int = 20,
        timeout: float = 90.0,
    ) -> list[TaintFlowPath]:
        if max_flows <= 0:
            return []
        source, sink = regex.compile(source_pattern), regex.compile(sink_pattern)
        sanitizer = regex.compile(sanitizer_pattern) if sanitizer_pattern else None
        deadline = time.monotonic() + timeout

        def matches(pattern: regex.Pattern, step: FlowStep) -> bool:
            return any(
                pattern.search(value, timeout=max(0, deadline - time.monotonic()))
                for value in (step["symbol"], step["code"])
            )

        async def query(result: TaintBackendResult) -> None:
            try:
                report = json.loads(await sandbox.read_work_file(_SARIF))
            except FileNotFoundError:
                return
            for steps, signal in _sarif_paths(report, result.warnings):
                if matches(source, steps[0]) and matches(sink, steps[-1]):
                    if sanitizer and any(matches(sanitizer, step) for step in steps):
                        continue
                    result.add_path(steps, signal)
                    if len(result.flows) == max_flows:
                        break

        result = await self._run(sandbox, timeout, query)
        if result.errors:
            raise RuntimeError("\n".join(result.errors))
        return result.flows
