import asyncio
import base64
import json
from pathlib import PurePosixPath
from unittest.mock import create_autospec

import pytest
import yaml

from app.services.audit_engine.blackboard.models import CustomTaintSpec, SastSignal
from app.services.audit_engine.intelligence.backends import (
    CodeQLBackend,
    JoernBackend,
    ProjectTaintSpec,
    TaintFlowPath,
    compile_joern_script,
    compile_mad_extension_pack,
    create_taint_backend,
)
from app.services.audit_engine.sandbox import ExecResult, SandboxProtocol

START = "__DEEPAUDIT_JOERN_JSON_START__"
END = "__DEEPAUDIT_JOERN_JSON_END__"
SARIF = ".codeql/results.sarif"


def executed(code=0, stdout="", stderr="", *, timed_out=False, truncated=False):
    return ExecResult(
        exit_code=code,
        stdout=stdout,
        stderr=stderr,
        duration_ms=1,
        timed_out=timed_out,
        truncated=truncated,
    )


class Sandbox:
    """Memory-backed work files and a strict command dispatcher behind the actual protocol."""

    def __init__(self, binaries=("joern-parse", "joern", "codeql")):
        self.protocol = create_autospec(SandboxProtocol, instance=True, spec_set=True)
        self.protocol.exec.side_effect = self.execute
        self.protocol.read_work_file.side_effect = self.read
        self.protocol.write_work_file.side_effect = self.write
        self.binaries = set(binaries)
        self.files = {}
        self.reports = {}
        self.create_errors = {}
        self.analyze_errors = {}
        self.parse = executed()
        self.joern = executed(stdout=f"{START}\n{END}\n")

    def read(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def write(self, path, content):
        assert not PurePosixPath(path).is_absolute() and ".." not in PurePosixPath(path).parts
        self.files[path] = content.encode() if isinstance(content, str) else content

    def execute(self, cmd, workdir="/workspace", timeout=60.0, env=None, max_output_bytes=512_000):
        if cmd[:2] == ["sh", "-c"]:
            if cmd[2].startswith("command -v"):
                names = [part.removeprefix("command -v ") for part in cmd[2].split(" && ")]
                return executed(0 if all(name in self.binaries for name in names) else 127)
            assert cmd[2] == "test -s /work/.joern/cpg.bin && test ! -e /work/.joern/building"
            return executed(
                0 if self.files.get(".joern/cpg.bin") and ".joern/building" not in self.files else 1
            )
        if cmd[0] == "joern-parse":
            assert cmd[:4] == ["joern-parse", "/workspace", "-o", "/work/.joern/cpg.bin"]
            self.write(".joern/cpg.bin", b"CPG")
            return self.parse
        if cmd == ["test", "-s", "/work/.joern/cpg.bin"]:
            return executed(0 if self.files.get(".joern/cpg.bin") else 1)
        if cmd == ["rm", "/work/.joern/building"]:
            del self.files[".joern/building"]
            return executed()
        if cmd == ["joern", "--script", "/work/.joern/query.sc"]:
            assert workdir == "/work/.joern"
            return self.joern
        if cmd[:3] == ["codeql", "database", "create"]:
            lang = cmd[3].removeprefix("/work/.codeql/db_")
            assert f"--language={lang}" in cmd and "--source-root=/workspace" in cmd
            if lang in self.create_errors and "--build-mode=none" in cmd:
                return self.create_errors[lang]
            return executed()
        if cmd[:3] == ["codeql", "database", "analyze"]:
            lang = cmd[3].removeprefix("/work/.codeql/db_")
            assert "--format=sarif-latest" in cmd and "--output=/work/.codeql/results.sarif" in cmd
            if lang in self.analyze_errors:
                return self.analyze_errors[lang]
            self.write(SARIF, json.dumps(self.reports[lang]))
            return executed()
        raise AssertionError(f"Unexpected sandbox command {cmd!r}")

    def commands(self, prefix):
        return [
            call.args[0]
            for call in self.protocol.exec.call_args_list
            if call.args[0][: len(prefix)] == prefix
        ]


def joern_row():
    return {
        "rule_id": "custom/store",
        "severity": "high",
        "cwe_id": "CWE-89",
        "message": "Taint reaches store",
        "steps": [
            {
                "file_path": "/workspace/api/input.py",
                "line": 8,
                "symbol": "fetch",
                "code": "req.fetch()",
            },
            {
                "file_path": "./domain/model.py",
                "line": 15,
                "symbol": "forward",
                "code": 'return "a\u2028b"',
            },
            {
                "file_path": "/workspace/db/out.py",
                "line": 22,
                "symbol": "store",
                "code": "store(value)",
            },
        ],
    }


def sarif(source_name="requestValue", sink_name="persist", *, language="python"):
    def loc(artifact, line, *, label=None, code=""):
        point = {
            "physicalLocation": {
                "artifactLocation": artifact,
                "region": {"startLine": line, "snippet": {"text": code}},
            }
        }
        if label:
            point["message"] = {"text": label}
        return {"location": point}

    origin = loc({"index": 0}, 3, code="req.read()")
    origin["location"]["logicalLocations"] = [{"index": 0}]
    safe = loc({"uri": "./lib/guard.py"}, 5, label="normalize", code="return sanitize(value)")
    mid = loc({"uri": "service.py", "uriBaseId": "LIB"}, 7, label="forward")
    mid["location"]["physicalLocation"]["contextRegion"] = {
        "startLine": 6,
        "snippet": {"text": "# sanitize other value\nforward(v)\nnext()"},
    }
    sink = loc({"uri": "file:///workspace/data/write.py"}, 21, label=sink_name, code="store(value)")
    rule = {
        "id": f"{language}/custom-store",
        "properties": {
            "tags": ["security", "external/cwe/cwe-089"],
            "security-severity": "8.4",
        },
    }
    item = {
        "rule": {"index": 0, "toolComponent": {"index": 0}},
        "level": "warning",
        "message": {"text": "A database write uses input"},
        "locations": [mid["location"]],
        "codeFlows": [
            {
                "threadFlows": [
                    {"locations": [{"index": 0}, safe, sink]},
                    {"locations": [{"index": 0}, mid, sink]},
                ]
            },
            {"threadFlows": [{"locations": [mid, sink]}]},
        ],
    }
    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {"name": "CodeQL"},
                    "extensions": [{"name": "queries", "rules": [rule]}],
                },
                "originalUriBaseIds": {
                    "%SRCROOT%": {"uri": "file:///workspace/"},
                    "LIB": {"uri": "lib/", "uriBaseId": "%SRCROOT%"},
                },
                "artifacts": [
                    {"location": {"uriBaseId": "%SRCROOT%", "uri": "api/request%20data.py"}}
                ],
                "logicalLocations": [{"fullyQualifiedName": source_name}],
                "threadFlowLocations": [origin],
                "results": [item, {"ruleId": "location-only", "locations": [sink["location"]]}],
            }
        ],
    }


def test_factory_licenses_and_blackboard_adaptation():
    assert create_taint_backend("standard") is None
    assert isinstance(create_taint_backend("deep_joern"), JoernBackend)
    assert isinstance(create_taint_backend("deep_codeql"), CodeQLBackend)
    assert "Apache License 2.0" in JoernBackend.license_notice
    for term in (
        "open-source",
        "academic",
        "Private commercial",
        "GitHub Advanced Security",
        "LICENSE.md",
    ):
        assert term in CodeQLBackend.license_notice
    legacy = CustomTaintSpec(
        sources=[{"symbol": "readInput"}],
        sinks=[{"name": "store"}],
        sanitizers=[{"method_pattern": "clean"}],
        notes="from checkpoint",
    )
    spec = ProjectTaintSpec.model_validate(legacy)
    assert spec.sources[0].method_pattern == "readInput"
    assert spec.sinks[0].arg_index == 0
    assert spec.sanitizers[0].name == "clean" and spec.notes == legacy.notes


@pytest.mark.parametrize(
    ("backend", "installed"),
    [
        (JoernBackend(), ["joern"]),
        (JoernBackend(), ["joern-parse"]),
        (CodeQLBackend(), []),
    ],
)
async def test_missing_binaries_are_optional(backend, installed):
    box = Sandbox(installed)
    assert not await backend.is_available(box.protocol)
    results = [
        await backend.build(box.protocol, ["python"]),
        await backend.run_taint_analysis(box.protocol),
    ]
    for result in results:
        assert not result.available and not result.built
        assert result.warnings and not result.errors and not result.flows and not result.signals
    assert await backend.query_flows(box.protocol, "source", "sink") == []
    assert not box.files


@pytest.mark.parametrize(
    ("languages", "frontend"),
    [
        (["c", "c++"], "NEWC"),
        (["Java"], "JAVASRC"),
        (["JS", "ts"], "JSSRC"),
        (["python"], "PYTHONSRC"),
        (["golang"], "GOLANG"),
        (["php"], "PHP"),
        (["Kotlin"], "KOTLIN"),
        (["Ruby"], "RUBYSRC"),
        (["C#"], "CSHARPSRC"),
        (["java", "go"], None),
        ([], None),
    ],
)
async def test_joern_build_frontends(languages, frontend):
    box = Sandbox()
    result = await JoernBackend().build(box.protocol, languages, timeout=12)
    assert result.available and result.built and not result.errors
    (cmd,) = box.commands(["joern-parse"])
    assert cmd[4:] == (["--language", frontend] if frontend else [])
    assert bool(result.warnings) == (languages == ["java", "go"])
    assert ".joern/building" not in box.files


def test_joern_compiler_quotes_data_and_emits_scoped_traversals():
    name = 'Reader "east" \\ copy\nnext($value)'
    pattern = 'read"\\path\twith space'
    unicode_escape = r"literal\u0022"
    spec = ProjectTaintSpec(
        sources=[
            {
                "name": name,
                "method_pattern": pattern,
                "class_pattern": unicode_escape,
                "param_index": 2,
                "language": "python",
                "kind": "remote",
            }
        ],
        sinks=[
            {
                "name": "project-store",
                "method_pattern": "save",
                "arg_index": 1,
                "class_pattern": "db.Store",
                "cwe_id": "CWE-89",
                "language": "java",
            }
        ],
        sanitizers=[{"name": "改行", "method_pattern": "clean", "language": "ruby"}],
    )
    script = compile_joern_script(spec)
    assert name not in script and json.dumps(name) in script
    assert pattern not in script and json.dumps(pattern) in script
    assert unicode_escape not in script
    for value in [unicode_escape, "改行"]:
        assert base64.b64encode(value.encode()).decode() in script
    assert 'List(".py"), 2' in script and 'List(".java"), 1, "CWE-89"' in script
    assert "joern/sql-injection" in script and "external-input" in script
    assert 'loadFromFile("/work/.joern/cpg.bin")' in script
    assert "sink.reachableByFlows(source)" in script and "!nodes.exists(sanitized)" in script
    assert script.index(START) < script.index("println(ujson.write(row))") < script.index(END)


async def test_joern_analysis_and_interactive_queries_use_cached_cpg():
    box = Sandbox()
    backend = JoernBackend()
    await backend.build(box.protocol, ["python"])
    row = joern_row()
    external = {
        **row,
        "steps": [{**step, "file_path": "/outside/file.py"} for step in row["steps"]],
    }
    record = json.dumps(row, ensure_ascii=False)
    box.joern = executed(
        stdout="\n".join([record, START, record, "broken", json.dumps(external), END, record])
    )
    result = await backend.run_taint_analysis(
        box.protocol,
        ProjectTaintSpec(
            sinks=[{"name": "project-store", "method_pattern": "store", "cwe_id": "CWE-89"}],
        ),
    )
    assert result.built and result.available and not result.errors
    assert "2 malformed" in result.warnings[0]
    assert b"project-store" in box.read(".joern/query.sc")
    (path,) = result.flows
    assert isinstance(path, TaintFlowPath)
    assert (path.source_file, path.source_line, path.source_symbol) == ("api/input.py", 8, "fetch")
    assert (path.sink_file, path.sink_line, path.sink_symbol) == ("db/out.py", 22, "store")
    assert path.steps[1] == {**row["steps"][1], "file_path": "domain/model.py"}
    (signal,) = result.signals
    assert isinstance(signal, SastSignal)
    assert (signal.file_path, signal.line_start, signal.snippet) == (
        "db/out.py",
        22,
        "store(value)",
    )
    assert signal.cwe_id == path.cwe_id == "CWE-89" and signal.rule_id == path.rule_id
    assert signal.cluster_key and signal.signal_id
    box.joern = executed(stdout="\n".join([START, record, record, END]))
    paths = await JoernBackend().query_flows(box.protocol, 'read"Value', "store", "clean", 1)
    assert paths == [path]
    script = box.read(".joern/query.sc").decode()
    assert json.dumps('read"Value') in script and '"clean"' in script and ".take(1)" in script
    assert "joern/sql-injection" not in script and '"store"' in script
    assert len(box.commands(["joern-parse"])) == 1


@pytest.mark.parametrize(
    "outcome",
    [
        executed(stdout=START),
        executed(stdout=START + "\n" + END, truncated=True),
        executed(124, timed_out=True),
        executed(1, stderr="query failed"),
    ],
)
async def test_joern_incomplete_results_do_not_become_findings(outcome):
    box = Sandbox()
    box.write(".joern/cpg.bin", b"cached")
    box.joern = outcome
    result = await JoernBackend().run_taint_analysis(box.protocol)
    assert result.available and result.built and result.errors and not result.flows


async def test_joern_failed_rebuild_invalidates_partial_graph():
    box = Sandbox()
    backend = JoernBackend()
    assert (await backend.build(box.protocol, ["java"])).built
    box.parse = executed(1, stderr="parse failed")
    result = await backend.build(box.protocol, ["java"])
    assert result.errors and not result.built
    assert await backend.query_flows(box.protocol, "read", "write") == []
    assert not box.commands(["joern", "--script"])
    box.parse = executed()
    assert (await backend.build(box.protocol, ["java"])).built


@pytest.mark.parametrize(
    ("language", "pack", "owner", "prefix"),
    [
        ("Python", "python", "acme.Input", ["acme.Input", "Member"]),
        ("TypeScript", "javascript", "acme", ["acme", "Member"]),
        ("ruby", "ruby", "Acme::Input", ["Acme::Input", "Method"]),
        ("kotlin", "java", r"acme\.Input", ["acme", "Input", True]),
        ("C#", "csharp", "Acme.Input", ["Acme", "Input", True]),
        ("C++", "cpp", "Acme::Input", ["Acme", "Input", True]),
        ("go", "go", "example.org/api.Input", ["example.org/api", "Input", True]),
    ],
)
def test_mad_pack_tuple_schemas(language, pack, owner, prefix):
    base = {"language": language, "class_pattern": owner}
    spec = ProjectTaintSpec(
        sources=[
            {**base, "method_pattern": "fetch", "kind": "remote"},
            {**base, "method_pattern": "populate", "param_index": 1, "kind": "remote"},
        ],
        sinks=[{**base, "method_pattern": "store|persist", "arg_index": 2, "cwe_id": "CWE-89"}],
        sanitizers=[{**base, "method_pattern": "clean"}],
    )
    files = compile_mad_extension_pack(spec)
    assert set(files) == {"qlpack.yml", "models.yml"}
    manifest = yaml.safe_load(files["qlpack.yml"])
    assert manifest["extensionTargets"] == {f"codeql/{pack}-all": "*"}
    assert manifest["dataExtensions"] == ["models.yml"]
    groups = {}
    for extension in yaml.safe_load(files["models.yml"])["extensions"]:
        assert extension["addsTo"]["pack"] == f"codeql/{pack}-all"
        groups[extension["addsTo"]["extensible"]] = extension["data"]
    assert set(groups) == {"sourceModel", "sinkModel", "barrierModel"}

    def expected(name, access, kind):
        if len(prefix) == 2:
            return [prefix[0], f"{prefix[1]}[{name}].{access}", kind]
        return [*prefix, name, "", "", access, kind, "manual"]

    assert groups["sourceModel"] == [
        expected("fetch", "ReturnValue", "remote"),
        expected("populate", "Argument[1]", "remote"),
    ]
    assert groups["sinkModel"] == [
        expected(name, "Argument[2]", "sql-injection") for name in ["store", "persist"]
    ]
    assert expected("clean", "ReturnValue", "sql-injection") in groups["barrierModel"]


def test_mad_unrepresentable_models_are_reported():
    spec = ProjectTaintSpec(
        sources=[{"method_pattern": "read.*", "language": "java"}],
        sinks=[{"method_pattern": "persist", "cwe_id": "CWE-99999", "language": "java"}],
    )
    warnings = []
    files = compile_mad_extension_pack(spec, warnings=warnings)
    assert len(warnings) == 2
    assert yaml.safe_load(files["models.yml"]) == {"extensions": []}
    with pytest.raises(ValueError, match="concrete"):
        compile_mad_extension_pack(spec)


def test_generic_model_keeps_valid_languages_when_an_owner_is_required_elsewhere():
    spec = ProjectTaintSpec(sources=[{"method_pattern": "input"}])
    warnings = []
    files = compile_mad_extension_pack(spec, ["java", "python"], warnings=warnings)
    assert len(warnings) == 1 and "java" in warnings[0]
    (extension,) = yaml.safe_load(files["models.yml"])["extensions"]
    assert extension["addsTo"] == {"pack": "codeql/python-all", "extensible": "sourceModel"}
    assert extension["data"] == [["builtins", "Member[input].ReturnValue", "remote"]]


async def test_codeql_create_routes_deduplicates_and_recovers_supported_languages():
    box = Sandbox()
    box.create_errors.update(
        {
            lang: executed(2, stderr=f"{lang} does not support build mode none")
            for lang in ["go", "cpp"]
        }
    )
    result = await CodeQLBackend().build(
        box.protocol,
        [
            "Python",
            "C",
            "C++",
            "Java",
            "kotlin",
            "js",
            "typescript",
            "Go",
            "C#",
            "Ruby",
            "php",
        ],
    )
    assert result.available and result.built and not result.errors
    dbs = json.loads(box.read(".codeql/databases.json"))
    assert dbs == ["csharp", "go", "java-kotlin", "javascript-typescript", "python", "ruby"]
    assert all(
        any(name in warning for warning in result.warnings) for name in ("cpp", "php", "Kotlin")
    )
    creates = box.commands(["codeql", "database", "create"])
    assert len(creates) == 8
    assert len([cmd for cmd in creates if "--build-mode=none" in cmd]) == 4
    (fallback,) = [c for c in box.protocol.exec.call_args_list if c.kwargs.get("env")]
    assert fallback.args[0][3].endswith("/db_go") and "--build-mode=none" not in fallback.args[0]
    assert fallback.kwargs["env"]["CODEQL_EXTRACTOR_GO_BUILD_TRACING"] == "off"


async def test_codeql_multi_database_analysis_pack_activation_and_cached_queries():
    box = Sandbox()
    box.reports.update(python=sarif(), ruby=sarif("rubyRead", "rubyWrite", language="ruby"))
    await CodeQLBackend().build(box.protocol, ["python", "ruby"])
    spec = ProjectTaintSpec(
        sinks=[
            {
                "language": "python",
                "method_pattern": "store",
                "class_pattern": "db",
                "arg_index": 1,
                "cwe_id": "CWE-89",
            }
        ]
    )
    backend = CodeQLBackend()
    result = await backend.run_taint_analysis(box.protocol, spec)
    assert result.available and result.built and not result.errors and not result.warnings
    assert len(result.flows) == 6 and len(result.signals) == 2
    path = result.flows[1]
    assert (path.backend, path.cwe_id, path.severity) == ("codeql", "CWE-89", "high")
    assert (path.source_symbol, path.source_file, path.source_line) == (
        "requestValue",
        "api/request data.py",
        3,
    )
    assert (path.sink_symbol, path.sink_file, path.sink_line) == ("persist", "data/write.py", 21)
    assert path.steps[1] == {
        "file_path": "lib/service.py",
        "line": 7,
        "symbol": "forward",
        "code": "forward(v)",
    }
    assert (path.rule_id, path.message) == ("python/custom-store", "A database write uses input")
    signal = result.signals[0]
    assert (signal.file_path, signal.line_start, signal.tool_name) == (
        path.sink_file,
        path.sink_line,
        path.backend,
    )
    assert signal.snippet == "store(value)" and signal.rule_id == path.rule_id
    assert len(json.loads(box.read(SARIF))["runs"]) == 2
    manifest = yaml.safe_load(box.read(".codeql/mad_pack/qlpack.yml"))
    assert yaml.safe_load(box.read(".codeql/mad_pack/models.yml"))["extensions"]
    commands = box.commands(["codeql", "database", "analyze"])
    for cmd in commands:
        assert cmd[cmd.index("--additional-packs") + 1] == "/work/.codeql/mad_pack"
        assert cmd[cmd.index("--model-packs") + 1] == manifest["name"]
        assert "--rerun" in cmd
    fresh = CodeQLBackend()
    assert await fresh.query_flows(box.protocol, "req.*Value", "persist", "sanitize") == [path]
    assert await fresh.query_flows(box.protocol, r"req\.read", "store", max_flows=1) == [
        result.flows[0]
    ]
    assert len(await fresh.query_flows(box.protocol, "rubyRead", "rubyWrite")) == 2
    assert await fresh.query_flows(box.protocol, "missing", "persist") == []
    assert await fresh.query_flows(Sandbox().protocol, ".*", ".*") == []
    assert box.commands(["codeql", "database", "analyze"]) == commands


async def test_codeql_failed_analysis_and_rebuild_cannot_return_stale_flows():
    box = Sandbox()
    box.reports = {"python": sarif(), "ruby": sarif(language="ruby")}
    backend = CodeQLBackend()
    assert not (await backend.run_taint_analysis(box.protocol)).built
    await backend.build(box.protocol, ["python", "ruby"])
    assert len((await backend.run_taint_analysis(box.protocol)).flows) == 6
    box.analyze_errors["python"] = executed(1, stderr="cannot evaluate suite")
    retry = await backend.run_taint_analysis(box.protocol)
    assert retry.built and retry.errors and len(retry.flows) == 3
    assert len(json.loads(box.read(SARIF))["runs"]) == 1
    assert [p.rule_id for p in await backend.query_flows(box.protocol, ".*", ".*")] == [
        "ruby/custom-store"
    ] * 3
    assert "--additional-packs" not in box.commands(["codeql", "database", "analyze"])[-1]
    await backend.build(box.protocol, ["python"])
    assert await backend.query_flows(box.protocol, ".*", ".*") == []


async def test_codeql_rejects_incomplete_paths_without_conflating_threads():
    box = Sandbox()
    report = sarif()
    threads = report["runs"][0]["results"][0]["codeFlows"][0]["threadFlows"]
    threads.extend([{"locations": [{"index": 999}]}, {"locations": [{"index": 0}]}])
    threads[0]["locations"][1]["location"]["physicalLocation"]["artifactLocation"] = {
        "uri": "/work/out.py"
    }
    box.reports["python"] = report
    await CodeQLBackend().build(box.protocol, ["python"])
    result = await CodeQLBackend().run_taint_analysis(box.protocol)
    assert len(result.flows) == 2 and len(result.signals) == 1
    assert "3 incomplete" in result.warnings[0] and not result.errors


async def test_codeql_driver_rules_and_sink_ranges_keep_literal_percent_in_filenames():
    box = Sandbox()
    report = sarif()
    run = report["runs"][0]
    run["tool"]["driver"]["rules"] = run["tool"].pop("extensions")[0]["rules"]
    item = run["results"][0]
    del item["rule"]
    item["ruleIndex"] = 0
    physical = item["codeFlows"][0]["threadFlows"][0]["locations"][-1]["location"][
        "physicalLocation"
    ]
    physical["artifactLocation"] = {"uri": "file:///workspace/db/name%2520.py"}
    physical["region"]["endLine"] = 24
    box.reports["python"] = report
    backend = CodeQLBackend()
    await backend.build(box.protocol, ["python"])
    result = await backend.run_taint_analysis(box.protocol)
    assert not result.errors
    (signal,) = result.signals
    assert signal.file_path == result.flows[0].sink_file == "db/name%20.py"
    assert (signal.line_start, signal.line_end, signal.rule_id) == (21, 24, "python/custom-store")


async def test_concurrent_joern_queries_cannot_replace_another_tasks_script():
    box = Sandbox()
    box.write(".joern/cpg.bin", b"cached")
    first_running, release = asyncio.Event(), asyncio.Event()
    scripts = []

    async def invoke(cmd, **kwargs):
        if cmd[0] == "joern":
            if not first_running.is_set():
                first_running.set()
                await release.wait()
            scripts.append(box.read(".joern/query.sc"))
        return box.execute(cmd, **kwargs)

    box.protocol.exec.side_effect = invoke
    first = asyncio.create_task(JoernBackend().query_flows(box.protocol, "first", "sink"))
    await asyncio.wait_for(first_running.wait(), 2)
    second = asyncio.create_task(JoernBackend().query_flows(box.protocol, "second", "sink"))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, second)
    assert len(scripts) == 2 and b'"first"' in scripts[0] and b'"second"' in scripts[1]
