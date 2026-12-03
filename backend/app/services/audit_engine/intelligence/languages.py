"""Extract a single source file using its native Tree-sitter grammar."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath

from tree_sitter import Node, Parser, Range
from tree_sitter_language_pack import get_parser

from . import _grammars as g
from ._detection import file_risk, frameworks, handler_targets, is_entrypoint, registration
from .models import CallEdge, FileRecord, ImportRecord, SymbolRecord

EXTENSIONS = {
    "python": (".py",),
    "javascript": (".js", ".jsx", ".mjs", ".cjs"),
    "typescript": (".ts", ".tsx"),
    "vue": (".vue",),
    "java": (".java",),
    "kotlin": (".kt", ".kts"),
    "go": (".go",),
    "php": (".php",),
    "c": (".c", ".h"),
    "cpp": (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"),
    "csharp": (".cs",),
    "ruby": (".rb",),
    "rust": (".rs",),
    "xml": (".xml",),
}
LANGUAGE_BY_SUFFIX = {suffix: lang for lang, suffixes in EXTENSIONS.items() for suffix in suffixes}
GRAMMARS = {
    "python": g.Python(),
    "javascript": g.JavaScript(),
    "typescript": g.JavaScript(),
    "java": g.Jvm(),
    "kotlin": g.Kotlin(),
    "go": g.Go(),
    "php": g.Php(),
    "c": g.CFamily(),
    "cpp": g.CFamily(),
    "csharp": g.CSharp(),
    "ruby": g.Ruby(),
    "rust": g.Rust(),
    "xml": g.Xml(),
}
TYPE_KINDS = {"class", "struct", "interface"}
DECORATORS = {"annotation", "marker_annotation", "decorator", "attribute_list", "attribute_item"}
COMMENTS = {"comment", "block_comment", "line_comment", "multiline_comment"}


@dataclass(slots=True)
class ExtractedFile:
    record: FileRecord
    package: str
    frameworks: list[str]
    symbols: list[SymbolRecord]
    imports: list[ImportRecord]
    calls: list[CallEdge]
    declarations: set[str] = field(default_factory=set)
    default_exports: set[str] = field(default_factory=set)


def _decoration(node: Node) -> tuple[Node, list[Node]]:
    anchor = node
    parent = node.parent
    if parent and parent.type in {"decorated_definition", "export_statement"}:
        anchor = parent
    annotations = [c for c in anchor.named_children if c.type in DECORATORS]
    if anchor != node:
        annotations.extend(c for c in node.named_children if c.type in DECORATORS)
    modifiers = g.child(node, "modifiers")
    if modifiers:
        annotations.extend(c for c in modifiers.named_children if c.type in DECORATORS)
    previous = anchor.prev_named_sibling
    while previous and previous.type in DECORATORS:
        annotations.insert(0, previous)
        anchor, previous = previous, previous.prev_named_sibling
    return anchor, annotations


def _documentation(anchor: Node, language: str, body: Node | None) -> str | None:
    if language == "python" and body:
        stmt = next((c for c in body.named_children if c.type != "comment"), None)
        value = g.first(stmt) if stmt and stmt.type == "expression_statement" else stmt
        if value and value.type in {"string", "concatenated_string"}:
            try:
                doc = ast.literal_eval(g.text(value))
                if isinstance(doc, str):
                    return doc.strip()
            except (ValueError, SyntaxError):
                pass
    # Comments may precede a variable declaration/export rather than the arrow itself.
    while anchor.parent and anchor.parent.type in {
        "variable_declarator",
        "lexical_declaration",
        "variable_declaration",
        "export_statement",
        "type_declaration",
        "expression_statement",
    }:
        anchor = anchor.parent
    previous = anchor.prev_named_sibling
    if not previous and anchor.parent and anchor.parent.type == "body_statement":
        previous = anchor.parent.prev_named_sibling
    comments = []
    row = anchor.start_point.row
    while previous and previous.type in COMMENTS and row - previous.end_point.row <= 1:
        comments.append(g.text(previous).strip().strip("/*#").strip())
        row, previous = previous.start_point.row, previous.prev_named_sibling
    return "\n".join(reversed(comments)) or None


class _Walker:
    def __init__(self, path: str, source: bytes, language: str, file_root: Node):
        self.path = path
        self.source = source
        self.language = language
        self.file_root = file_root
        self.grammar = GRAMMARS[language]
        self.symbols: list[SymbolRecord] = []
        self.imports: list[ImportRecord] = []
        self.calls: list[CallEdge] = []
        self.declarations: set[str] = set()
        self.default_exports: set[str] = set()
        self.exported_names: set[str] = set()
        self.routers: set[str] = set()
        self.package = ""
        self.mybatis_statements: list[Node] | None = None
        self.file_symbol: SymbolRecord | None = None

    def symbol(
        self, node: Node, definition: g.Definition, scope: str, parent_kind: str
    ) -> SymbolRecord:
        anchor, annotations = _decoration(node)
        kind, name = definition.kind, definition.name
        if kind == "function" and (parent_kind in TYPE_KINDS or definition.owner):
            kind = "method"
        if definition.owner:
            scope = ".".join(filter(None, (scope, definition.owner.replace("::", "."))))
        qualified = ".".join(filter(None, (scope, name)))
        body = definition.body or node.child_by_field_name("body")
        start = anchor.start_point.row + 1
        end = max(start, node.end_point.row + int(node.end_point.column > 0))
        signature_start = node.start_byte
        if node.type in g.JavaScript.expressions and node.parent.type in {
            "variable_declarator",
            "assignment_expression",
            "public_field_definition",
            "field_definition",
            "pair",
        }:
            signature_start = node.parent.start_byte
            start = node.parent.start_point.row + 1
        header_end = body.start_byte if body else node.end_byte
        if body and (comment := g.child(node, *COMMENTS)) and comment.start_byte < header_end:
            header_end = comment.start_byte
        signature = self.source[signature_start:header_end].decode("utf-8", "replace").strip()
        symbol = SymbolRecord(
            f"{self.path}:{node.start_byte}:{kind}:{name}",
            self.path,
            name,
            qualified,
            kind,
            scope.rsplit(".", 1)[-1] or None,
            signature,
            _documentation(anchor, self.language, body),
            start,
            end,
            [g.text(a) for a in annotations],
        )
        self.symbols.append(symbol)
        if (
            kind in {"function", "method"}
            and not body
            and node.type
            not in {"primary_constructor", "secondary_constructor", "method", "singleton_method"}
        ):
            self.declarations.add(symbol.symbol_id)
        parent = node.parent
        if (
            parent
            and parent.type == "export_statement"
            and any(c.type == "default" for c in parent.children)
        ):
            self.default_exports.add(symbol.symbol_id)
        if (
            parent
            and parent.type == "assignment_expression"
            and g.text(parent.child_by_field_name("left")) == "module.exports"
        ):
            self.default_exports.add(symbol.symbol_id)
        return symbol

    def module(self) -> SymbolRecord:
        if self.file_symbol is None:
            root = self.file_root
            name = PurePosixPath(self.path).name
            self.file_symbol = SymbolRecord(
                f"{self.path}:module",
                self.path,
                name,
                name,
                "module",
                None,
                name,
                None,
                1,
                max(1, root.end_point.row + int(root.end_point.column > 0)),
                [],
            )
            self.symbols.append(self.file_symbol)
        return self.file_symbol

    def edge(self, caller: SymbolRecord, name: str, qualifier: str | None, line: int):
        self.calls.append(
            CallEdge(
                caller.symbol_id, self.path, caller.name, name, qualifier, None, None, line, 0.0
            )
        )

    def walk(self, root: Node):
        if isinstance(self.grammar, g.Xml):
            if mapper := self.grammar.mapper(root):
                self.package, self.mybatis_statements = mapper
                for node in self.mybatis_statements:
                    if definition := self.grammar.definition(node):
                        self.symbol(node, definition, self.package, "module")
            return
        # Visit iteratively: deeply nested expressions do not depend on Python's recursion limit.
        package_node = next(
            (
                n
                for n in root.named_children
                if n.type == self.grammar.package_type and not n.child_by_field_name("body")
            ),
            None,
        )
        if package_node:
            self.package = self.grammar.package(package_node).replace("\\", ".")
            self.file_symbol = self.symbol(
                package_node, g.Definition(self.package, "module"), "", ""
            )
        if self.language == "php" and PurePosixPath(self.path).name == "index.php":
            self.module()
        stack = [(root, self.package, "module", self.file_symbol)]
        while stack:
            node, scope, parent_kind, caller = stack.pop()
            if node == package_node or node.type in DECORATORS or node.type in COMMENTS:
                continue
            if node.type in self.grammar.import_types:
                imports = list(self.grammar.imports(node))
                if imports:
                    self.imports.extend(
                        ImportRecord(self.path, mod, name, alias, None, node.start_point.row + 1)
                        for mod, name, alias in imports
                    )
                    continue
            if isinstance(self.grammar, g.JavaScript):
                if binding := self.grammar.router_binding(node):
                    self.routers.add(binding)
                value = None
                if node.type == "export_statement" and any(
                    c.type == "default" for c in node.children
                ):
                    value = node.child_by_field_name("value")
                elif (
                    node.type == "assignment_expression"
                    and g.text(node.child_by_field_name("left")) == "module.exports"
                ):
                    value = node.child_by_field_name("right")
                if value and value.type == "identifier":
                    self.exported_names.add(g.text(value))
            definition = self.grammar.definition(node)
            if definition and definition.name:
                item = self.symbol(node, definition, scope, parent_kind)
                scope, parent_kind = item.qualified_name, item.kind
                if item.kind == "module":
                    scope = scope.replace("::", ".").replace("\\", ".")
                caller = item
            elif node.type == "impl_item":
                owner = g.text(node.child_by_field_name("type")).split("<")[0]
                scope, parent_kind = ".".join(filter(None, (scope, owner))), "struct"
            else:
                name, qualifier = self.grammar.call(node)
                if name:
                    args = node.child_by_field_name("arguments")
                    values = args.named_children if args else []
                    route = registration(
                        self.language, name, qualifier, values, self.path, self.routers
                    )
                    if route:
                        verb, pattern = route
                        label = f"{verb} {pattern}"
                        caller = self.symbol(
                            node, g.Definition(label, "route", body=args), scope, parent_kind
                        )
                        registration_name = ".".join(filter(None, (qualifier, name)))
                        caller.signature = f"{registration_name}({pattern!r})"
                        caller.decorators.append(caller.signature)
                        scope, parent_kind = caller.qualified_name, "route"
                        for handler, owner, line in handler_targets(values, self.language):
                            self.edge(caller, handler, owner, line)
                    else:
                        self.edge(
                            caller or self.module(), name, qualifier, node.start_point.row + 1
                        )
            stack.extend((c, scope, parent_kind, caller) for c in reversed(node.named_children))
        self.default_exports.update(
            s.symbol_id
            for s in self.symbols
            if s.parent_name is None and s.name in self.exported_names
        )


def _vue_scripts(root: Node) -> Iterator[tuple[str, Range]]:
    for element in root.named_children:
        if element.type != "script_element":
            continue
        tag = g.child(element, "start_tag")
        body = g.child(element, "raw_text")
        if tag is None or body is None or body.start_byte == body.end_byte:
            continue
        dialect = "javascript"
        for attr in tag.named_children:
            if g.text(g.child(attr, "attribute_name")).lower() == "lang":
                value = g.text(g.child(attr, "attribute_value", "quoted_attribute_value"))
                dialect = {"ts": "typescript", "tsx": "tsx"}.get(
                    value.strip("\"'").lower(), dialect
                )
                break
        yield dialect, body.range


class SourceExtractor:
    """A build reuses parsers, but each parse tree lives only for one extract() call."""

    def __init__(self):
        self.parsers: dict[str, Parser] = {}

    def _parse(self, dialect: str, source: bytes, region: Range | None = None) -> Node:
        if dialect not in self.parsers:
            self.parsers[dialect] = get_parser(dialect)
        parser = self.parsers[dialect]
        # Parse embedded scripts in the original buffer so every node keeps its SFC coordinates.
        parser.included_ranges = [region] if region is not None else []
        return parser.parse(source).root_node

    def extract(self, path: str, source: bytes, language: str) -> ExtractedFile:
        dialect = "tsx" if path.lower().endswith(".tsx") else language
        # .h is shared by C and C++. Use the C++ grammar for C++-specific declarations.
        if path.lower().endswith(".h") and re.search(
            rb"\b(?:namespace|class|template)\s+\w|::", source
        ):
            dialect = "cpp"
        root = self._parse(dialect, source)
        walker = _Walker(path, source, "javascript" if language == "vue" else language, root)
        if language == "vue":
            for script_dialect, region in _vue_scripts(root):
                walker.walk(self._parse(script_dialect, source, region))
        else:
            walker.walk(root)
        is_test, score, tags = file_risk(
            path,
            source.decode("utf-8", "replace"),
            any(is_entrypoint(s, s.symbol_id in walker.default_exports) for s in walker.symbols),
            mybatis_statements=walker.mybatis_statements,
        )
        record = FileRecord(
            path,
            language,
            source.count(b"\n") + int(bool(source) and not source.endswith(b"\n")),
            len(source),
            sha256(source).hexdigest(),
            is_test,
            score,
            tags,
        )
        return ExtractedFile(
            record,
            walker.package,
            frameworks(
                path,
                language,
                walker.imports,
                walker.symbols,
                is_mybatis_mapper=walker.mybatis_statements is not None,
            ),
            walker.symbols,
            walker.imports,
            walker.calls,
            walker.declarations,
            walker.default_exports,
        )
