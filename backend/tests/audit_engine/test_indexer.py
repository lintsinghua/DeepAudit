import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

import pytest
from app.services.audit_engine.agents.slicer import RiskWeightedSlicer
from app.services.audit_engine.intelligence import CodeIndex, CodeIntelligenceService
from app.services.audit_engine.intelligence._grammars import first
from app.services.audit_engine.sandbox import LocalProcessSandbox
from app.services.audit_engine.sast.normalizer import make_signal
from tree_sitter_language_pack import get_parser

GOLDEN = Path(__file__).resolve().parents[2] / "eval/fixtures/golden_v1"
CASES = json.loads((GOLDEN / "manifest.json").read_text())["cases"]
# Innermost definition first. Every adjacent pair must be an actual resolved, cross-file edge.
CHAINS = {
    "py_flask_sqli_chain": ("Flask", "run_report_query", "list_by_department", "department_report"),
    "py_fastapi_idor_auth": ("FastAPI", "verify_bearer_token", "get_order"),
    "py_safe_owasp_control": ("Flask", "ping_host", "safe_health"),
    "js_express_ssrf_vuln": ("Express", "dispatchWebhook", "POST /api/webhooks/test"),
    "js_express_ssrf_fixed": ("Express", "dispatchWebhook", "POST /api/webhooks/test"),
    "ts_archive_path_traversal": ("Express", "readExportArtifact", "downloadExportHandler"),
    "java_spring_cmdi_chain": ("Spring Boot", "renderHtmlToPdf", "generateReport", "exportPdf"),
    "go_gin_sqli_jwt": ("Gin", "SearchProducts", "ListProducts"),
    "php_deser_chain": ("vanilla PHP", "restoreProfileCookie", "loadProfile"),
    "cpp_parser_overflow": (None, "copy_packet_payload", "parse_frame", "handle_incoming_frame"),
}


@pytest.mark.parametrize("case", CASES, ids=[c["repo_path"] for c in CASES])
def test_golden_repositories(case):
    repo = GOLDEN / case["repo_path"]
    framework, first, *callers = CHAINS[repo.name]
    with CodeIndex(repo) as index:
        summary = index.build()
        assert summary.indexed_files == sum(p.is_file() for p in repo.rglob("*"))
        assert summary.total_call_edges > 0
        if framework:
            assert framework in summary.frameworks
            assert callers[-1] in {s.name for s in index.list_entrypoints()}
        node = index.get_call_hierarchy(first, direction="incoming", depth=len(callers))
        for caller in callers:
            parent = next(n for n in node["incoming"] if n["name"] == caller)
            assert node["file_path"] != parent["file_path"]
            refs = index.find_references(node["symbol_id"], file_path=node["file_path"])
            edge = next(e for e in refs if e.caller_symbol_id == parent["symbol_id"])
            assert edge.resolved_callee_id == node["symbol_id"] and edge.confidence == 0.95
            assert (
                node["name"] in (repo / parent["file_path"]).read_text().splitlines()[edge.line - 1]
            )
            assert any(
                n["symbol_id"] == node["symbol_id"]
                for n in index.get_call_hierarchy(
                    parent["symbol_id"], direction="outgoing", depth=1
                )["outgoing"]
            )
            node = parent
        assert node["incoming"] == []
        assert index.goto_definition(first)[0].name == first


def test_fts_terms_ranking_and_arbitrary_input():
    # A single multilingual index also exercises same-named JS functions in the paired fixtures.
    with CodeIndex(GOLDEN) as index:
        index.build()
        for query, lang, name in [
            ('"auth" -NOT:*', "python", "verify_bearer_token"),
            ("+(order) OR [??]", "python", "fetch_order_detail"),
            ("webhook() NEAR/2", "javascript", "dispatchWebhook"),
            ("'pdf' @ {", "java", "renderHtmlToPdf"),
        ]:
            assert name in {s.name for s in index.fts_search(query, lang)}
        assert index.fts_search("renderHtmlToPdf", limit=1)[0].name == "renderHtmlToPdf"
        for query in (
            "",
            " \0 ",
            '~!@#$%^&*()_+{}[]:;?/"',
            "🙂",
            "\ud800",
            '" OR "x* NEAR(',
            "OR " * 25000,
        ):
            assert isinstance(index.fts_search(query), list)
        assert not index.fts_search("pdf", "ruby")


def write_files(root, sources):
    for path, source in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source)


async def test_mybatis_statement_spans_signatures_and_navigation(tmp_path):
    path = "src/main/resources/mapper/UserMapper.xml"
    source = """<?xml version="1.0"?>
<mapper namespace="com.example.dao.UserMapper">
  <select
      id="findUsers" parameterType="Filter" resultType="User">
    SELECT id FROM users
    <if test="sort != null">ORDER BY ${sort}</if>
  </select>
  <insert id="addUser">INSERT INTO users (id) VALUES (#{id})</insert>
  <update id='rename'>
    UPDATE users SET name = #{name}
  </update>
  <delete id="removeUser">DELETE FROM users WHERE id = #{id}</delete>
  <sql id="columns">id, name</sql>
  <select>SELECT 1</select>
</mapper>
"""
    write_files(tmp_path, {path: source})
    with CodeIndex(tmp_path) as index:
        summary = index.build()
        assert summary.languages == {"xml": 1} and summary.frameworks == ["MyBatis"]
        symbols = index.get_file_outline(path)
        assert [(s.name, s.line_start, s.line_end) for s in symbols] == [
            ("findUsers", 3, 7),
            ("addUser", 8, 8),
            ("rename", 9, 11),
            ("removeUser", 12, 12),
            ("columns", 13, 13),
        ]
        assert all(
            s.kind == "query" and s.qualified_name == f"com.example.dao.UserMapper.{s.name}"
            for s in symbols
        )
        query = symbols[0]
        assert (
            query.signature
            == '<select\n      id="findUsers" parameterType="Filter" resultType="User">'
        )
        assert symbols[2].signature == "<update id='rename'>"
        service = CodeIntelligenceService(index, LocalProcessSandbox())
        assert await service.code_search("findUsers", mode="fts", language="xml") == [query]
        nav = await service.symbol_nav("goto_definition", query.qualified_name, file_path=path)
        assert [s["symbol_id"] for s in nav["results"]] == [query.symbol_id]
        assert (
            service.read_code(path, "symbol", symbol_name="rename").splitlines()[-1]
            == "11:   </update>"
        )
        await service.close()


@pytest.mark.parametrize(
    "sql",
    [
        '<select id="list">SELECT id FROM users ORDER BY ${sort}</select>',
        '<select id="list">SELECT &#36;{a &lt; b ? first : second} FROM users</select>',
        '<sql id="order"><if test="sort != null"><![CDATA[ORDER BY ${sort}]]></if></sql>',
    ],
)
def test_mybatis_interpolation_risk_and_mapper_interface_slices(tmp_path, sql):
    mapper = "src/main/resources/mapper/UserMapper.xml"
    safe = "src/main/resources/lookups/ById.xml"
    interface = "src/main/java/com/example/SafeLookup.java"
    unrelated = "src/main/java/other/SafeLookup.java"
    write_files(
        tmp_path,
        {
            mapper: f'<mapper namespace="com.example.UserMapper">{sql}</mapper>',
            safe: r"""<mapper namespace="com.example.SafeLookup">
          <resultMap id="user" type="${userType}"/>
          <select id="byId"><!-- ORDER BY ${ignored} -->
            SELECT id FROM users WHERE id = #{id} AND label = '\${literal}'
            <include refid="${fragment}"/>
          </select>
        </mapper>""",
            interface: "package com.example; public interface SafeLookup { int byId(int id); }",
            unrelated: "package other; public interface SafeLookup { int byId(int id); }",
        },
    )
    with CodeIndex(tmp_path) as index:
        records = {f.file_path: f for f in index.build().high_risk_files}
        assert {"sql", "mybatis_sql_interpolation"} <= set(records[mapper].risk_tags)
        assert records[mapper].risk_score >= 0.5
        assert records[safe].risk_score < records[mapper].risk_score
        assert "mybatis_sql_interpolation" not in records[safe].risk_tags
        slicer = RiskWeightedSlicer()
        slices = slicer.plan(index, [])
        assert any(mapper in s.target_files and s.priority in {"P0", "P1"} for s in slices)
        assert any({safe, interface} <= set(s.target_files) for s in slices)
        assert all(unrelated not in s.target_files for s in slices)
        low = make_signal("semgrep", "style", mapper, 1, 1, "Style", "low")
        assert any(
            low.signal_id in s.signal_ids and s.priority == "P1" for s in slicer.plan(index, [low])
        )


def test_mybatis_doctype_unnamespaced_and_incomplete_mappers(tmp_path):
    write_files(
        tmp_path,
        {
            "dtd/empty.xml": '<!DOCTYPE mapper SYSTEM "https://mybatis.org/dtd/mybatis-3-mapper.dtd">\n<mapper/>',
            "fragment.xml": '<mapper><sql id="col&#117;mns"/></mapper>',
            "unfinished.xml": '<mapper namespace="demo.Users">\n<select id="one">SELECT 1</select>\n',
        },
    )
    with CodeIndex(tmp_path) as index:
        assert index.build().indexed_files == 3
        assert index.get_repo_map("dtd").frameworks == ["MyBatis"]
        (fragment,) = index.get_file_outline("fragment.xml")
        assert (fragment.qualified_name, fragment.signature) == (
            "columns",
            '<sql id="col&#117;mns"/>',
        )
        (query,) = index.get_file_outline("unfinished.xml")
        assert (query.qualified_name, query.line_start, query.line_end) == ("demo.Users.one", 2, 2)


def test_regular_and_malformed_xml_are_indexed_without_mybatis_metadata(tmp_path):
    files = {
        "pom.xml": "<project><version>${revision}</version></project>",
        "logback.xml": '<configuration><property name="sql" value="${level}"/></configuration>',
        "web.xml": '<web-app><select id="option">${option}</select></web-app>',
        "spring.xml": '<beans><mapper namespace="example"><sql id="x">${x}</sql></mapper></beans>',
        "broken.xml": '<beans><select id="bad">unfinished',
        "empty.xml": "",
    }
    write_files(tmp_path, files)
    with CodeIndex(tmp_path) as index:
        summary = index.build()
        assert summary.languages == {"xml": len(files)}
        assert (summary.total_symbols, summary.frameworks, summary.high_risk_files) == (0, [], [])


def test_first_returns_none_without_named_children():
    module = get_parser("python").parse(b"pass\n").root_node
    statement = first(module)
    assert statement is not None and statement.type == "pass_statement"
    assert first(statement) is None


def test_source_metadata_and_repo_map(tmp_path):
    source = '''from flask import Flask
app = Flask(__name__)

@app.get("/orders")
def list_orders():
    """Look up open orders."""
    return query_orders()
'''
    write_files(
        tmp_path,
        {"web/api/orders.py": source, "tests/test_orders.py": source, "notes.txt": "notes"},
    )
    with CodeIndex(tmp_path, tmp_path / ".audit_index.sqlite") as index:
        summary = index.build()
        assert (summary.total_files, summary.indexed_files, summary.languages) == (
            3,
            2,
            {"python": 2},
        )
        assert summary.frameworks == ["Flask"]
        handler, test = summary.high_risk_files
        assert (handler.line_count, handler.byte_size, handler.sha256) == (
            7,
            len(source.encode()),
            hashlib.sha256(source.encode()).hexdigest(),
        )
        assert "route" in handler.risk_tags and not handler.is_test
        assert test.is_test and handler.risk_score > test.risk_score
        assert index.get_repo_map("web", max_depth=0).top_directories == []
        sub = index.get_repo_map("web", max_depth=1, top_risk_limit=0)
        assert (sub.total_files, sub.indexed_files, sub.total_call_edges) == (1, 1, 2)
        assert sub.top_directories == [{"directory": "web/api", "file_count": 1}]
        assert not sub.high_risk_files
        symbol = next(
            s for s in index.get_file_outline(handler.file_path) if s.name == "list_orders"
        )
        assert (symbol.line_start, symbol.line_end) == (4, 7)
        assert symbol.decorators == ['@app.get("/orders")']
        assert symbol.docstring == "Look up open orders."
        assert index.read_symbol(symbol.symbol_id) == (
            symbol,
            '4: @app.get("/orders")\n5: def list_orders():\n6:     """Look up open orders."""\n7:     return query_orders()',
        )
        assert index.fts_search('"open" orders', limit=1)
        (tmp_path / handler.file_path).write_text("\n" + source)
        assert index.read_symbol(symbol.symbol_id) is None


@pytest.mark.parametrize(
    ("path", "source", "kinds", "caller", "called", "owner", "framework"),
    [
        (
            "src/Api.kt",
            "package web\nimport org.springframework.web.bind.annotation.GetMapping\n"
            'interface Store {\n fun get(): String\n}\nclass Api(val svc: Store) {\n @GetMapping("/a")\n'
            " fun read(): String = svc.get()\n}",
            {"Store": "interface", "read": "method"},
            "read",
            "get",
            "svc",
            "Spring Boot",
        ),
        (
            "app.cs",
            "using Microsoft.AspNetCore.Mvc;\nnamespace Web;\nclass Store { public int Count() => 1; }\n"
            'class Api { [HttpGet("/a")] public int Read() => svc.Count(); }',
            {"Store": "class", "Read": "method"},
            "Read",
            "Count",
            "svc",
            "ASP.NET",
        ),
        (
            "app/controllers/api.rb",
            "require 'rails'\nmodule Web\n class ApiController < ApplicationController\n"
            "  # Return orders.\n  def list\n   @store.lookup(1)\n  end\n end\nend",
            {"Web": "module", "ApiController": "class", "list": "method"},
            "list",
            "lookup",
            "@store",
            "Rails",
        ),
        (
            "src/api.rs",
            'use actix_web::get;\nstruct Store;\nimpl Store {\n /// Order list.\n #[get("/a")]\n'
            " fn read(&self) { self.client.fetch(); }\n}",
            {"Store": "struct", "read": "method"},
            "read",
            "fetch",
            "self.client",
            "Actix",
        ),
        (
            "native.c",
            '#include "util.h"\nstruct Store { int n; };\nint read(void) { return fetch(); }',
            {"Store": "struct", "read": "function"},
            "read",
            "fetch",
            None,
            None,
        ),
        (
            "app.tsx",
            'import {Controller, Get} from "@nestjs/common";\n@Controller("/api")\nexport class Api {\n'
            ' @Get("/a")\n read() { this.store.fetch(); return <p/>; }\n}',
            {"Api": "class", "read": "method"},
            "read",
            "fetch",
            "this.store",
            "NestJS",
        ),
    ],
    ids=["kotlin", "csharp", "ruby", "rust", "c", "tsx"],
)
def test_language_families(tmp_path, path, source, kinds, caller, called, owner, framework):
    write_files(tmp_path, {path: source})
    with CodeIndex(tmp_path) as index:
        summary = index.build()
        outline = index.get_file_outline(path)
        assert kinds.items() <= {s.name: s.kind for s in outline if s.name in kinds}.items()
        (edge,) = index.find_references(called)
        assert (edge.caller_name, edge.callee_qualifier) == (caller, owner)
        if framework:
            assert framework in summary.frameworks
            symbol = next(s for s in index.list_entrypoints() if s.name == caller)
            if framework in {"Spring Boot", "ASP.NET", "Actix", "NestJS"}:
                assert symbol.decorators
            if framework in {"Rails", "Actix"}:
                assert "order" in symbol.docstring.lower()


def test_alternate_extensions_use_their_grammar(tmp_path):
    groups = [
        (("js", "jsx", "mjs", "cjs"), "javascript", "const read = () => 1;"),
        (("ts", "tsx"), "typescript", "const read = (): number => 1;"),
        (("kt", "kts"), "kotlin", "fun read() = 1"),
        (("c", "h"), "c", "int read(void) { return 1; }"),
        (
            ("cpp", "cc", "cxx", "hpp", "hh", "hxx"),
            "cpp",
            "namespace api { int read() { return 1; } }",
        ),
    ]
    for extensions, _, source in groups:
        write_files(tmp_path, {f"unit.{ext}": source for ext in extensions})
    with CodeIndex(tmp_path) as index:
        summary = index.build()
        assert summary.languages == {
            language: len(extensions) for extensions, language, _ in groups
        }
        for extensions, _, _ in groups:
            for ext in extensions:
                assert index.read_symbol("read", f"unit.{ext}")[0].kind == "function"


def test_vue_scripts_keep_sfc_lines_and_resolve_imports(tmp_path):
    sources = {
        "Card.vue": """<template>你好</template>
<script>import { label } from "./labels";
export function render(value) {
  return label(value);
}
</script>
""",
        "App.vue": """<!-- <script>ignored()</script> -->
<template><div v-html="title" /></template>
<script lang="ts">
import { label } from "./labels";
label("component");
</script>
<script
  setup lang='ts' generic="T extends string">
import { render as show } from "./Card.vue";
interface Props { value: string }
const title = (props: Props): string => {
  return show(props.value);
};
title({ value: "ready" });
</script>
""",
        "labels.ts": "export const label = (value: string) => value;",
        "main.js": 'import { render } from "./Card";\nrender("ready");',
    }
    write_files(tmp_path, sources)
    with CodeIndex(tmp_path) as index:
        summary = index.build(target_files=sources)
        assert summary.languages == {"vue": 2, "typescript": 1, "javascript": 1}
        assert summary.frameworks == ["Vue"]
        (risky,) = summary.high_risk_files
        assert risky.file_path == "App.vue" and "xss" in risky.risk_tags and risky.risk_score > 0

        outline = {
            s.name: (s.kind, s.line_start, s.line_end) for s in index.get_file_outline("App.vue")
        }
        assert outline == {
            "App.vue": ("module", 1, 15),
            "Props": ("interface", 10, 10),
            "title": ("function", 11, 13),
        }
        render, code = index.read_symbol("render", "Card.vue")
        assert (render.line_start, render.line_end) == (3, 5)
        assert code == "3: export function render(value) {\n4:   return label(value);\n5: }"
        with closing(sqlite3.connect(index.db_path)) as db:
            imports = db.execute(
                "SELECT file_path, line, resolved_file_path FROM imports ORDER BY file_path, line"
            ).fetchall()
        assert imports == [
            ("App.vue", 4, "labels.ts"),
            ("App.vue", 9, "Card.vue"),
            ("Card.vue", 2, "labels.ts"),
            ("main.js", 1, "Card.vue"),
        ]
        for name, path, sites in (
            ("label", "labels.ts", [("App.vue", 5), ("render", 4)]),
            ("render", "Card.vue", [("title", 12), ("main.js", 2)]),
        ):
            edges = index.find_references(name, path)
            assert [(e.caller_name, e.line) for e in edges] == sites
            assert all(e.confidence == 0.95 for e in edges)
        (call,) = index.find_references("title", "App.vue")
        assert (call.caller_symbol_id, call.line) == ("App.vue:module", 14)
        assert not index.find_references("ignored")


def test_vue_tsx_and_template_only_components(tmp_path):
    write_files(
        tmp_path,
        {
            "Label.vue": """<script setup lang="tsx">
interface Props { text: string }
const view = (props: Props) => <b>{format(props.text)}</b>;
</script>
""",
            "Static.vue": '<template><div v-html="content"></div></template>',
        },
    )
    with CodeIndex(tmp_path) as index:
        summary = index.build()
        assert summary.languages == {"vue": 2} and summary.frameworks == ["Vue"]
        assert index.read_symbol("Props", "Label.vue")[0].kind == "interface"
        (call,) = index.find_references("format")
        assert (call.caller_name, call.line) == ("view", 3)
        assert not index.get_file_outline("Static.vue")
        (risky,) = summary.high_risk_files
        assert risky.file_path == "Static.vue" and "xss" in risky.risk_tags


@pytest.mark.parametrize(
    "sink", ["el.innerHTML = text", "document.write(text)", "{ dangerouslySetInnerHTML: value }"]
)
def test_vue_script_html_sinks(tmp_path, sink):
    write_files(tmp_path, {"Render.vue": f"<script>const render = () => ({sink});</script>"})
    with CodeIndex(tmp_path) as index:
        (record,) = index.build().high_risk_files
        assert record.risk_tags == ["xss"] and record.risk_score > 0


def test_relative_imports_shadowing_aliases_and_confidence(tmp_path):
    write_files(
        tmp_path,
        {
            "pkg/one.py": "class Left:\n def read(self): return 1\n",
            "pkg/two.py": "class Right:\n def read(self): return 2\n",
            "pkg/api.py": "from .one import Left as L\nfrom . import two as other\n"
            "def first(): return L.read()\ndef second(): return other.Right.read()\n",
            "utils.py": "def unique(): pass\n",
            "standalone.py": "def call():\n unique()\n Left.read()\n service.read()\n",
            "js/a.ts": "export function fetchItem() { return 1; }\n",
            "js/b.ts": "export const fetchItem = () => 2;\n",
            "js/main.ts": 'import {fetchItem as pick} from "./b";\nexport const run = () => pick();\n',
            "js/router.cjs": 'const {fetchItem: handle} = require("./a");\nrouter.post("/pick", handle);\n',
            "js/default.js": "const primary = () => 1;\nexport default primary;",
            "js/module.cjs": "function primary() { return 2; }\nmodule.exports = primary;",
            "js/select.js": 'import choose from "./default"; const pick = require("./module.cjs");\n'
            "function select() { return choose() + pick(); }",
            "php/a/Store.php": "<?php class A { function fetch() {} }",
            "php/b/Store.php": "<?php class B { function fetch() {} }",
            "php/api.php": "<?php require_once(__DIR__ . '/b/Store.php'); "
            "function load($store) { return $store->fetch(); }",
        },
    )
    with CodeIndex(tmp_path) as index:
        index.build()
        defs = index.goto_definition("read", from_file="pkg/api.py", qualifier="other.Right")
        assert [s.file_path for s in defs] == ["pkg/two.py", "pkg/one.py"]
        assert index.goto_definition("pick", "js/main.ts")[0].file_path == "js/b.ts"
        (first,) = [
            e for e in index.find_references("read", "pkg/one.py") if e.caller_name == "first"
        ]
        assert first.confidence == 0.95 and first.callee_qualifier == "L"
        (second,) = index.find_references("read", "pkg/two.py")
        assert second.callee_qualifier == "other.Right"
        standalone = {
            e.callee_qualifier: e for e in index.find_references("read") if e.caller_name == "call"
        }
        assert standalone["Left"].confidence == 0.6
        assert standalone["service"].resolved_callee_id is None
        assert index.find_references("unique")[0].confidence == 0.8
        for file, name in (("js/a.ts", "POST /pick"), ("js/b.ts", "run")):
            (edge,) = index.find_references("fetchItem", file)
            assert (edge.caller_name, edge.confidence) == (name, 0.95)
        for file, alias in (("js/default.js", "choose"), ("js/module.cjs", "pick")):
            (edge,) = index.find_references("primary", file)
            assert (edge.callee_name, edge.confidence) == (alias, 0.95)
        (edge,) = index.find_references("fetch", "php/b/Store.php")
        assert (edge.caller_name, edge.confidence) == ("load", 0.95)


def test_package_import_with_multiple_files_and_registered_handlers(tmp_path):
    write_files(
        tmp_path,
        {
            "catalog/a.go": "package catalog\nfunc Unrelated() {}\n",
            "catalog/b.go": "package catalog\nfunc List() {}\n",
            "other/b.go": "package other\nfunc List() {}\n",
            "api.go": 'package app\nimport c "example.com/shop/catalog"\nfunc routes() { r.GET("/items", c.List) }\n',
            "app/api/items/route.ts": "export function GET() { return 1; }",
            "src/app.rs": 'use axum::Router;\nfn list() {}\nfn routes() { Router::new().route("/items", get(list)); }',
            "urls.py": 'from django.urls import path\nfrom views import home\nurlpatterns = [path("", home)]\n',
            "views.py": "def home(request): pass\n",
            "routes.php": "<?php use Illuminate\\Support\\Facades\\Route; Route::get('/items', [Items::class, 'show']);",
            "Items.php": "<?php class Items { public function show() {} }",
            "symfony.php": "<?php use Symfony\\Component\\Routing\\Attribute\\Route;\nclass Api { #[Route('/x')] function view() {} }",
        },
    )
    with CodeIndex(tmp_path) as index:
        summary = index.build()
        assert {"Axum", "Django", "Next.js", "Laravel", "Symfony"} <= set(summary.frameworks)
        for name, path, route in (
            ("List", "catalog/b.go", "GET /items"),
            ("list", "src/app.rs", "ROUTE /items"),
            ("home", "views.py", "PATH "),
            ("show", "Items.php", "GET /items"),
        ):
            assert [
                n["name"] for n in index.get_call_hierarchy(name, path, "incoming")["incoming"]
            ] == [route]
        assert not index.find_references("List", "other/b.go")
        assert {"GET", "view"} <= {s.name for s in index.list_entrypoints()}


def test_cycles_depth_and_node_budget(tmp_path):
    write_files(
        tmp_path, {"cycle.py": "def a(): b(); c()\ndef b(): a()\ndef c(): d()\ndef d(): pass\n"}
    )
    with CodeIndex(tmp_path) as index:
        index.build()
        root = index.get_call_hierarchy("a", direction="both", depth=4)
        assert [n["name"] for n in root["incoming"]] == ["b"]
        branches = {n["name"]: n["outgoing"] for n in root["outgoing"]}
        assert branches["b"] == [] and [n["name"] for n in branches["c"]] == ["d"]
        assert not index.get_call_hierarchy("a", depth=0)["outgoing"]
        assert not index.get_call_hierarchy("a", direction="outgoing", depth=1)["outgoing"][1][
            "outgoing"
        ]
        limited = index.get_call_hierarchy("a", max_nodes=2)
        assert len(limited["incoming"]) + len(limited["outgoing"]) == 1
        assert not index.get_call_hierarchy("missing")


def test_exclusions_target_files_wal_reopen_and_atomic_rebuild(tmp_path):
    root = tmp_path / "repo"
    sources = {
        "main.py": "def original(): pass",
        "sub/new.py": "def replacement(): pass",
        "assets/bundle.min.js": "function skip() {}",
        "excluded/custom.py": "def skip(): pass",
    }
    for directory in (
        ".git",
        "node_modules",
        "vendor",
        "dist",
        "build",
        "target",
        "__pycache__",
        ".venv",
        "venv",
        ".next",
        "coverage",
    ):
        sources[f"{directory}/file.py"] = "def skip(): pass"
    write_files(root, sources)
    (root / "large.py").write_bytes(b"x" * (1024 * 1024 + 1))
    (root / "binary.py").write_bytes(b"abc\0def")
    (root / "binary-data.js").write_bytes(b"\xff\xfe" * 100)
    (root / "alias.py").symlink_to(root / "main.py")
    (root / "link").symlink_to(root / "sub", target_is_directory=True)
    db_path = tmp_path / "index.sqlite"
    with CodeIndex(root, db_path) as index:
        summary = index.build(exclude_patterns=["excluded/**"])
        assert (summary.total_files, summary.indexed_files, summary.total_symbols) == (2, 2, 2)
    with CodeIndex(root, db_path) as index, closing(sqlite3.connect(db_path)) as reader:
        assert reader.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert (
            "fts5"
            in reader.execute("SELECT sql FROM sqlite_master WHERE name='symbol_fts'").fetchone()[0]
        )
        assert index.read_symbol("original") is not None

        def interrupted():
            yield "sub/new.py"
            assert reader.execute("SELECT count(*) FROM files").fetchone()[0] == 2
            raise RuntimeError("interrupted build")

        with pytest.raises(RuntimeError, match="interrupted build"):
            index.build(target_files=interrupted())
        assert index.fts_search("original")
        selected = [
            "sub/new.py",
            "sub/new.py",
            "vendor/file.py",
            "link/new.py",
            "../outside.py",
            "excluded/custom.py",
        ]
        summary = index.build(exclude_patterns=["custom.py"], target_files=selected)
        assert (summary.total_files, summary.indexed_files, summary.total_symbols) == (1, 1, 1)
        assert index.fts_search("original") == [] and index.read_symbol("replacement")


def test_1500_file_repository(tmp_path):
    # Repeated local names in 1,500 files exercise lookup locality as well as parser throughput.
    snippets = {
        "py": "def do_work(): return 1\ndef job_{i}(): return do_work()\n",
        "js": "export function do_work() {{ return 1; }}\nconst job_{i} = () => do_work();\n",
        "ts": 'import {{do_work as run}} from "../group{previous_group}/unit_{previous}.js";\n'
        "export function job_{i}(): number {{ return run(); }}\n",
        "go": "package batch\nfunc do_work() int {{ return 1 }}\nfunc job_{i}() int {{ return do_work() }}\n",
        "cpp": "int do_work() {{ return 1; }}\nint job_{i}() {{ return do_work(); }}\n",
        "rs": "fn do_work() -> i32 {{1}}\nfn job_{i}() -> i32 {{ do_work() }}\n",
    }
    for i in range(1500):
        ext = tuple(snippets)[i % len(snippets)]
        source = snippets[ext].format(i=i, previous=i - 1, previous_group=(i - 1) % 25)
        write_files(tmp_path, {f"group{i % 25}/unit_{i}.{ext}": source})
    with CodeIndex(tmp_path) as index:
        start = perf_counter()
        summary = index.build()
        build_time = perf_counter() - start
        assert (summary.indexed_files, summary.total_call_edges, len(summary.languages)) == (
            1500,
            1500,
            6,
        )
        assert build_time < 15
        start = perf_counter()
        graph = index.get_call_hierarchy("do_work", "group1/unit_1.js", "incoming")
        hierarchy_time = perf_counter() - start
        assert {n["name"] for n in graph["incoming"]} == {"job_1", "job_2"}
        start = perf_counter()
        hits = index.fts_search("work", limit=20)
        search_time = perf_counter() - start
        assert len(hits) == 20
        assert hierarchy_time + search_time < 0.1
        print(
            f"Indexing {build_time:.3f}s, hierarchy {hierarchy_time * 1000:.2f}ms, FTS {search_time * 1000:.2f}ms"
        )
