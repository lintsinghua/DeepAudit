"""Build and query a task's Joern code property graph."""

from __future__ import annotations

import base64
import json
import operator
from pathlib import Path
from string import Template

from ...sandbox import SandboxProtocol
from ...sast.normalizer import make_signal
from ...sast.runner import REPORT_BYTES, check_result
from ..languages import EXTENSIONS
from .base import (
    MethodSpec,
    ProjectTaintSpec,
    SinkSpec,
    SourceSpec,
    TaintBackend,
    TaintBackendResult,
    TaintFlowPath,
    flow_step,
    language_name,
)

_CPG = "/work/.joern/cpg.bin"
_START = "__DEEPAUDIT_JOERN_JSON_START__"
_END = "__DEEPAUDIT_JOERN_JSON_END__"
_FRONTENDS = {
    "c": "NEWC",
    "cpp": "NEWC",
    "c-cpp": "NEWC",
    "java": "JAVASRC",
    "kotlin": "KOTLIN",
    "javascript": "JSSRC",
    "typescript": "JSSRC",
    "javascript-typescript": "JSSRC",
    "python": "PYTHONSRC",
    "go": "GOLANG",
    "php": "PHP",
    "ruby": "RUBYSRC",
    "csharp": "CSHARPSRC",
}
_DEFAULTS = ProjectTaintSpec(
    sources=[
        SourceSpec(
            name="external-input",
            method_pattern="input|raw_input|readLine|readline|readln|gets|getParameter|getHeader|FormValue|QueryParam",
        ),
        SourceSpec(
            name="receive-buffer", method_pattern="recv|recvfrom", language="C/C++", param_index=1
        ),
    ],
    sinks=[
        SinkSpec(
            name="joern/sql-injection",
            method_pattern="executeQuery|executeUpdate|execute|executemany|rawQuery",
            cwe_id="CWE-89",
        ),
        SinkSpec(
            name="joern/command-injection",
            method_pattern="system|popen|shell_exec|execCommand",
            cwe_id="CWE-78",
        ),
        SinkSpec(
            name="joern/html-injection",
            method_pattern="sendHtml|writeHtml|setHtml",
            cwe_id="CWE-79",
        ),
    ],
)
_HTML_ESCAPE = MethodSpec(
    name="html-escape", method_pattern="htmlspecialchars|htmlentities|escapeHtml4"
)


def _scala_string(value: str) -> str:
    # Plain, non-interpolated Scala literals accept JSON's escapes for printable ASCII,
    # quotes and whitespace. Keep Unicode escapes out of the Scala lexer entirely.
    if (
        value.isascii()
        and "\\u" not in value
        and all(c.isprintable() or c in "\b\f\n\r\t" for c in value)
    ):
        return json.dumps(value)
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    return f'new String(java.util.Base64.getDecoder.decode("{encoded}"), java.nio.charset.StandardCharsets.UTF_8)'


def _model(row: MethodSpec, index: int = -1, cwe: str = "") -> str:
    lang = language_name(row.language or "")
    languages = {
        "c-cpp": ("c", "cpp"),
        "javascript-typescript": ("javascript", "typescript"),
        "java-kotlin": ("java", "kotlin"),
    }.get(lang, (lang,))
    suffixes = [suffix for lang in languages for suffix in EXTENSIONS.get(lang, ())]
    if row.language and not suffixes:
        raise ValueError(f"Unsupported Joern model language: {row.language}")
    quoted = ", ".join(map(_scala_string, suffixes))
    return (
        f"Model({_scala_string(row.name)}, {_scala_string(row.method_pattern)}, "
        f"{_scala_string(row.class_pattern or '')}, List({quoted}), {index}, {_scala_string(cwe)})"
    )


def compile_joern_script(
    spec: ProjectTaintSpec | None = None,
    *,
    source_pattern: str | None = None,
    sink_pattern: str | None = None,
    sanitizer_pattern: str | None = None,
    max_flows: int | None = None,
) -> str:
    """Compile baseline plus project models, or just the interactive endpoint patterns."""
    spec = ProjectTaintSpec.model_validate(spec) if spec is not None else ProjectTaintSpec()
    interactive = source_pattern is not None or sink_pattern is not None
    if interactive:
        if not source_pattern or not sink_pattern:
            raise ValueError("A taint query requires both source and sink patterns")
        sources = [_model(MethodSpec(name="query-source", method_pattern=source_pattern))]
        sinks = [_model(MethodSpec(name="joern/taint-query", method_pattern=sink_pattern))]
        sanitizers = (
            [_model(MethodSpec(method_pattern=sanitizer_pattern))] if sanitizer_pattern else []
        )
    else:
        sources = [
            _model(s, s.param_index if s.param_index is not None else -1)
            for s in [*_DEFAULTS.sources, *spec.sources]
        ]
        sinks = [_model(s, s.arg_index, s.cwe_id or "") for s in [*_DEFAULTS.sinks, *spec.sinks]]
        sanitizers = [_model(_HTML_ESCAPE, cwe="CWE-79"), *(_model(s) for s in spec.sanitizers)]

    def scala_list(rows: list[str]) -> str:
        return "List[Model](\n    " + ",\n    ".join(rows) + "\n  )"

    limit = (
        "Int.MaxValue" if max_flows is None else min(2**31 - 1, max(0, operator.index(max_flows)))
    )
    template = Template(Path(__file__).with_name("joern_query.sc").read_text(encoding="utf-8"))
    return template.substitute(
        sources=scala_list(sources),
        sinks=scala_list(sinks),
        sanitizers=scala_list(sanitizers),
        interactive=str(interactive).lower(),
        limit=limit,
    )


def _parse_output(output: str, result: TaintBackendResult) -> None:
    # Split only on LF. Source snippets can contain valid JSON characters such as U+2028.
    lines = [line.strip() for line in output.split("\n")]
    try:
        start = lines.index(_START)
        stop = lines.index(_END, start + 1)
    except ValueError as exc:
        raise ValueError("Incomplete Joern JSON output (missing sentinel)") from exc
    skipped = 0
    for line in lines[start + 1 : stop]:
        if not line:
            continue
        try:
            row = json.loads(line)
            steps = [
                flow_step(s["file_path"], s["line"], s["symbol"], s["code"]) for s in row["steps"]
            ]
            if len(steps) < 2:
                raise ValueError("Missing flow endpoint")
            sink = steps[-1]
            signal = make_signal(
                "joern",
                row["rule_id"],
                sink["file_path"],
                sink["line"],
                sink["line"],
                row["message"],
                row["severity"],
                row.get("cwe_id"),
                sink["code"],
            )
            result.add_path(steps, signal)
        except (KeyError, TypeError, ValueError):
            skipped += 1
    if skipped:
        result.warnings.append(f"Skipped {skipped} malformed or unlocated Joern flow(s).")


class JoernBackend(TaintBackend):
    name = "joern"
    license_notice = "Joern is licensed under the Apache License 2.0."
    binaries = ("joern-parse", "joern")

    async def build(
        self,
        sandbox: SandboxProtocol,
        languages: list[str],
        timeout: float = 300.0,
    ) -> TaintBackendResult:
        async def parse(result: TaintBackendResult) -> None:
            frontends = {_FRONTENDS.get(language_name(lang)) for lang in languages}
            cmd = ["joern-parse", "/workspace", "-o", _CPG]
            if len(frontends) == 1 and None not in frontends:
                cmd.extend(["--language", frontends.pop()])
            elif len(frontends) > 1:
                result.warnings.append(
                    "Joern auto-detection selects one frontend for this mixed-language CPG."
                )
            # A killed parser can leave a partially written binary.
            await sandbox.write_work_file(".joern/building", "")
            check_result(
                "joern-parse", await sandbox.exec(cmd, workdir="/work/.joern", timeout=timeout)
            )
            check_result("Joern CPG", await sandbox.exec(["test", "-s", _CPG]))
            check_result("Joern build marker", await sandbox.exec(["rm", "/work/.joern/building"]))
            result.built = True

        return await self._run(sandbox, timeout, parse)

    async def _query(
        self,
        sandbox: SandboxProtocol,
        timeout: float,
        result: TaintBackendResult,
        script: str,
    ) -> None:
        cached = await sandbox.exec(
            ["sh", "-c", f"test -s {_CPG} && test ! -e /work/.joern/building"]
        )
        if cached.exit_code == 1:
            result.warnings.append("Build the Joern CPG before querying it.")
            return
        check_result("Joern CPG", cached)
        result.built = True
        await sandbox.write_work_file(".joern/query.sc", script)
        run = await sandbox.exec(
            ["joern", "--script", "/work/.joern/query.sc"],
            workdir="/work/.joern",
            timeout=timeout,
            max_output_bytes=REPORT_BYTES,
        )
        check_result("joern", run)
        _parse_output(run.stdout, result)

    async def run_taint_analysis(
        self,
        sandbox: SandboxProtocol,
        spec: ProjectTaintSpec | None = None,
        timeout: float = 180.0,
    ) -> TaintBackendResult:
        return await self._run(
            sandbox,
            timeout,
            lambda result: self._query(
                sandbox,
                timeout,
                result,
                compile_joern_script(spec),
            ),
        )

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
        script = compile_joern_script(
            source_pattern=source_pattern,
            sink_pattern=sink_pattern,
            sanitizer_pattern=sanitizer_pattern,
            max_flows=max_flows,
        )
        result = await self._run(
            sandbox, timeout, lambda r: self._query(sandbox, timeout, r, script)
        )
        if result.errors:
            raise RuntimeError("\n".join(result.errors))
        return result.flows[:max_flows]
