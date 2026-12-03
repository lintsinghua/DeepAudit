"""Tree-sitter grammar adapters. The walker owns scope, source spans and storage."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from html import unescape
from itertools import groupby

from tree_sitter import Node

from .models import SymbolKind


def text(node: Node | None) -> str:
    return node.text.decode("utf-8", "replace") if node is not None else ""


def child(node: Node, *types: str) -> Node | None:
    return next((part for part in node.named_children if part.type in types), None)


def first(node: Node) -> Node | None:
    return node.named_child(0) if node.named_child_count else None


def literal(node: Node | None) -> str | None:
    """A static string argument. Interpolated paths do not identify an import or route."""
    if node is None:
        return None
    if node.type in {"argument", "value_argument", "array_element_initializer"}:
        node = first(node)
    if node is None or node.type not in {
        "string",
        "string_literal",
        "encapsed_string",
        "interpreted_string_literal",
        "raw_string_literal",
        "template_string",
        "system_lib_string",
    }:
        return None
    if any(
        p.type in {"interpolation", "template_substitution", "variable_name"}
        for p in node.named_children
    ):
        return None
    value = text(node)
    start = re.match(r"""(?i:[rub]*)['"]|[<\x60]""", value)
    return value[start.end() : -1] if start else None


def target(node: Node | None) -> tuple[str, str | None]:
    """Return the terminal identifier and the original receiver, including chained receivers."""
    if node is None:
        return "", None
    if node.type in {"parenthesized_expression", "argument", "value_argument"}:
        return target(first(node))
    if node.type in {"template_function", "generic_function", "generic_name", "generic_type"}:
        return target(
            node.child_by_field_name("function") or node.child_by_field_name("name") or first(node)
        )
    if node.type == "conditional_access_expression":
        binding = child(node, "member_binding_expression")
        return target(binding)[0], text(node.child_by_field_name("condition"))
    for key in ("attribute", "property", "field", "name"):
        name = node.child_by_field_name(key)
        if name is not None:
            leaf, inner = target(name)
            prefix = node.text[: name.start_byte - node.start_byte].decode("utf-8", "replace")
            owner = prefix.rstrip(".?:->\\ ") if prefix else ""
            if inner:
                owner = prefix + inner
            return leaf, owner or None
    if node.type in {
        "identifier",
        "type_identifier",
        "simple_identifier",
        "field_identifier",
        "name",
        "property_identifier",
        "private_property_identifier",
        "constant",
        "operator_name",
        "destructor_name",
        "variable_name",
        "operator",
        "namespace_identifier",
    }:
        return text(node), None
    if node.type in {"qualified_name", "navigation_expression", "scope_resolution"}:
        parts = re.split(r"\?\.|\.|::|\\", text(node))
        return parts[-1], text(node)[: -len(parts[-1])].rstrip(".?:\\") or None
    return "", None


Import = tuple[str, str | None, str | None]


@dataclass(slots=True)
class Definition:
    name: str
    kind: SymbolKind
    owner: str | None = None
    body: Node | None = None


class Grammar:
    kinds: dict[str, SymbolKind] = {}
    import_types: set[str] = set()
    package_type = ""

    def definition(self, node: Node) -> Definition | None:
        kind = self.kinds.get(node.type)
        if kind:
            return Definition(text(node.child_by_field_name("name")), kind)
        return None

    def package(self, node: Node) -> str:
        return text(node.child_by_field_name("name") or first(node))

    def imports(self, node: Node) -> Iterator[Import]:
        return iter(())

    def call(self, node: Node) -> tuple[str, str | None]:
        if node.type in {"call", "call_expression", "invocation_expression", "new_expression"}:
            return target(
                node.child_by_field_name("function") or node.child_by_field_name("constructor")
            )
        if node.type in {
            "method_invocation",
            "scoped_call_expression",
            "member_call_expression",
            "nullsafe_member_call_expression",
        }:
            owner = node.child_by_field_name("object") or node.child_by_field_name("scope")
            return text(node.child_by_field_name("name")), text(owner) or None
        if node.type == "object_creation_expression":
            return target(node.child_by_field_name("type") or child(node, "name", "qualified_name"))
        return "", None


class Python(Grammar):
    kinds = {"function_definition": "function", "class_definition": "class"}
    import_types = {"import_statement", "import_from_statement"}

    def imports(self, node: Node) -> Iterator[Import]:
        module = text(node.child_by_field_name("module_name"))
        for item in node.children_by_field_name("name"):
            name = text(item.child_by_field_name("name") or item)
            alias = text(item.child_by_field_name("alias")) or None
            yield (module, name, alias) if module else (name, None, alias)
        if child(node, "wildcard_import"):
            yield module, "*", None


class JavaScript(Grammar):
    kinds = {
        "function_declaration": "function",
        "generator_function_declaration": "function",
        "class_declaration": "class",
        "abstract_class_declaration": "class",
        "interface_declaration": "interface",
        "internal_module": "module",
        "method_definition": "method",
        "method_signature": "method",
        "abstract_method_signature": "method",
        "function_signature": "function",
    }
    expressions = {"arrow_function", "function_expression", "generator_function", "class"}
    import_types = {"import_statement", "call_expression"}

    @staticmethod
    def router_binding(node: Node) -> str | None:
        if node.type not in {"variable_declarator", "assignment_expression"}:
            return None
        value = node.child_by_field_name("value") or node.child_by_field_name("right")
        if value and value.type == "call_expression":
            factory, _ = target(value.child_by_field_name("function"))
            if factory in {"express", "Router"}:
                return text(node.child_by_field_name("name") or node.child_by_field_name("left"))
        return None

    def definition(self, node: Node) -> Definition | None:
        if node.type not in self.expressions:
            return super().definition(node)
        parent = node.parent
        binding = None
        if parent.type in {
            "variable_declarator",
            "public_field_definition",
            "field_definition",
            "pair",
            "assignment_expression",
        }:
            for key in ("name", "property", "key", "left"):
                binding = parent.child_by_field_name(key)
                if binding:
                    break
        name = target(binding or node.child_by_field_name("name"))[0]
        if not name and parent.type == "export_statement":
            name = "default"
        return Definition(name, "class" if node.type == "class" else "function") if name else None

    def imports(self, node: Node) -> Iterator[Import]:
        if node.type == "import_statement":
            module = literal(node.child_by_field_name("source"))
            if module is None:
                return
            clause = child(node, "import_clause")
            if clause is None:
                yield module, None, None
                return
            for part in clause.named_children:
                if part.type == "identifier":
                    yield module, "default", text(part)
                elif part.type == "namespace_import":
                    yield module, "*", text(first(part))
                elif part.type == "named_imports":
                    for item in part.named_children:
                        if item.type == "import_specifier":
                            yield (
                                module,
                                text(item.child_by_field_name("name")),
                                text(item.child_by_field_name("alias")) or None,
                            )
            return
        function = node.child_by_field_name("function")
        if function is None or function.type != "identifier" or text(function) != "require":
            return
        args = node.child_by_field_name("arguments")
        module = literal(first(args)) if args else None
        if module is None:
            return
        parent = node.parent
        member = None
        if parent.type == "member_expression":
            member = text(parent.child_by_field_name("property"))
            parent = parent.parent
        binding = (
            parent.child_by_field_name("name") if parent.type == "variable_declarator" else None
        )
        if binding and binding.type == "object_pattern":
            for part in binding.named_children:
                if part.type == "pair_pattern":
                    yield (
                        module,
                        text(part.child_by_field_name("key")),
                        text(part.child_by_field_name("value")),
                    )
                elif part.type == "shorthand_property_identifier_pattern":
                    yield module, text(part), None
        else:
            yield module, member, text(binding) or None


class Jvm(Grammar):
    kinds = {
        "class_declaration": "class",
        "record_declaration": "class",
        "enum_declaration": "class",
        "interface_declaration": "interface",
        "annotation_type_declaration": "interface",
        "method_declaration": "method",
        "constructor_declaration": "method",
        "compact_constructor_declaration": "method",
    }
    import_types = {"import_declaration", "import_header"}
    package_type = "package_declaration"

    def imports(self, node: Node) -> Iterator[Import]:
        path = text(first(node))
        name = path.rsplit(".", 1)[-1]
        if any(c.type in {"asterisk", "*", "wildcard_import"} for c in node.children):
            name = "*"
        alias = child(node, "import_alias")
        yield path, name, text(first(alias)) if alias else None


class Kotlin(Jvm):
    package_type = "package_header"

    def definition(self, node: Node) -> Definition | None:
        if node.type in {"class_declaration", "object_declaration"}:
            kind = "interface" if any(c.type == "interface" for c in node.children) else "class"
            return Definition(
                text(child(node, "type_identifier")), kind, body=child(node, "class_body")
            )
        if node.type == "function_declaration":
            return Definition(
                text(child(node, "simple_identifier")),
                "function",
                body=child(node, "function_body"),
            )
        if node.type in {"primary_constructor", "secondary_constructor"}:
            owner = node.parent
            while owner and owner.type != "class_declaration":
                owner = owner.parent
            if owner:
                return Definition(
                    text(child(owner, "type_identifier")), "method", body=child(node, "statements")
                )
        return None

    def call(self, node: Node) -> tuple[str, str | None]:
        if node.type == "call_expression":
            return target(first(node))
        return super().call(node)


class Go(Grammar):
    package_type = "package_clause"
    kinds = {"function_declaration": "function", "method_elem": "method"}
    import_types = {"import_spec"}

    def definition(self, node: Node) -> Definition | None:
        if node.type == "type_spec":
            value = node.child_by_field_name("type")
            if value and value.type in {"struct_type", "interface_type"}:
                kind = "struct" if value.type == "struct_type" else "interface"
                return Definition(text(node.child_by_field_name("name")), kind, body=first(value))
        if node.type == "method_declaration":
            receiver = node.child_by_field_name("receiver")
            param = child(receiver, "parameter_declaration") if receiver else None
            owner = text(param.child_by_field_name("type")) if param else ""
            return Definition(
                text(node.child_by_field_name("name")), "method", owner.lstrip("*").split("[")[0]
            )
        return super().definition(node)

    def imports(self, node: Node) -> Iterator[Import]:
        path = literal(node.child_by_field_name("path"))
        if path:
            yield path, None, text(node.child_by_field_name("name")) or None


class Php(Grammar):
    kinds = {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "trait_declaration": "interface",
        "method_declaration": "method",
        "function_definition": "function",
        "namespace_definition": "module",
    }
    package_type = "namespace_definition"
    import_types = {
        "namespace_use_declaration",
        "require_expression",
        "require_once_expression",
        "include_expression",
        "include_once_expression",
    }

    def imports(self, node: Node) -> Iterator[Import]:
        if node.type == "namespace_use_declaration":
            group = child(node, "namespace_use_group")
            prefix = text(child(node, "namespace_name")) if group else ""
            for item in (group or node).named_children:
                if item.type == "namespace_use_clause":
                    path = text(first(item))
                    if prefix:
                        path = prefix + "\\" + path
                    yield (
                        path,
                        path.rsplit("\\", 1)[-1],
                        text(item.child_by_field_name("alias")) or None,
                    )
        else:
            value = first(node)
            while value and value.type == "parenthesized_expression":
                value = first(value)
            if (
                value
                and value.type == "binary_expression"
                and text(value.child_by_field_name("left")) == "__DIR__"
            ):
                path = literal(value.child_by_field_name("right"))
                if path:
                    yield "./" + path.lstrip("/"), None, None
            elif path := literal(value):
                yield path, None, None

    def call(self, node: Node) -> tuple[str, str | None]:
        if node.type == "function_call_expression":
            return target(node.child_by_field_name("function"))
        return super().call(node)


class CFamily(Grammar):
    kinds = {
        "struct_specifier": "struct",
        "union_specifier": "struct",
        "class_specifier": "class",
        "namespace_definition": "module",
    }
    import_types = {"preproc_include", "using_declaration"}

    def definition(self, node: Node) -> Definition | None:
        if node.type in {"function_definition", "declaration", "field_declaration"}:
            declarator = node.child_by_field_name("declarator")
            while declarator and declarator.type in {"pointer_declarator", "reference_declarator"}:
                declarator = declarator.child_by_field_name("declarator") or first(declarator)
            if declarator and declarator.type == "function_declarator":
                name, owner = target(declarator.child_by_field_name("declarator"))
                return Definition(name, "method" if owner else "function", owner)
        if node.type in {"struct_specifier", "class_specifier", "union_specifier"}:
            if node.child_by_field_name("body") is None:
                return None  # Referring to a tag is not a new definition.
            if not node.child_by_field_name("name") and node.parent.type == "type_definition":
                return Definition(text(node.parent.child_by_field_name("declarator")), "struct")
        return super().definition(node)

    def imports(self, node: Node) -> Iterator[Import]:
        if node.type == "preproc_include":
            path = literal(node.child_by_field_name("path"))
            if path:
                yield path, None, None
        else:
            path = text(first(node))
            if path:
                yield path, path.rsplit("::", 1)[-1], None


class CSharp(Grammar):
    package_type = "file_scoped_namespace_declaration"
    kinds = {
        "class_declaration": "class",
        "record_declaration": "class",
        "struct_declaration": "struct",
        "interface_declaration": "interface",
        "method_declaration": "method",
        "constructor_declaration": "method",
        "local_function_statement": "function",
        "namespace_declaration": "module",
    }
    import_types = {"using_directive"}

    def imports(self, node: Node) -> Iterator[Import]:
        path = text(node.named_children[-1])
        yield path, None, text(node.child_by_field_name("name")) or None


class Ruby(Grammar):
    kinds = {"method": "method", "singleton_method": "method", "class": "class", "module": "module"}
    import_types = {"call"}

    def imports(self, node: Node) -> Iterator[Import]:
        method = text(node.child_by_field_name("method"))
        args = node.child_by_field_name("arguments")
        if method in {"require", "require_relative", "load"} and args:
            path = literal(first(args))
            if path:
                yield ("./" + path if method == "require_relative" else path), None, None

    def call(self, node: Node) -> tuple[str, str | None]:
        if node.type == "call":
            return text(node.child_by_field_name("method")), text(
                node.child_by_field_name("receiver")
            ) or None
        return "", None


class Rust(Grammar):
    kinds = {
        "function_item": "function",
        "function_signature_item": "method",
        "struct_item": "struct",
        "trait_item": "interface",
        "mod_item": "module",
        "enum_item": "class",
    }
    import_types = {"use_declaration"}

    def imports(self, node: Node) -> Iterator[Import]:
        pending = [(node.child_by_field_name("argument"), "")]
        while pending:
            item, prefix = pending.pop()
            if item is None:
                continue
            if item.type == "scoped_use_list":
                pending.append(
                    (
                        item.child_by_field_name("list"),
                        prefix + text(item.child_by_field_name("path")) + "::",
                    )
                )
            elif item.type == "use_list":
                pending.extend((part, prefix) for part in reversed(item.named_children))
            else:
                imported = (
                    item.child_by_field_name("path") if item.type == "use_as_clause" else item
                )
                path = prefix + text(imported)
                path = path.removesuffix("::self")
                yield (
                    path,
                    path.rsplit("::", 1)[-1],
                    text(item.child_by_field_name("alias")) or None,
                )


class Xml(Grammar):
    statement_tags = {"select", "insert", "update", "delete", "sql"}
    _reference = re.compile(r"&(?:amp|lt|gt|quot|apos|#[0-9]{1,7}|#x[0-9A-Fa-f]{1,6});")

    @classmethod
    def _value(cls, raw: str) -> str:
        # Decode only built-in XML references, without resolving a document's external DTD.
        return cls._reference.sub(lambda ref: unescape(ref[0]), raw)

    @classmethod
    def _attribute(cls, tag: Node, name: str) -> str:
        for attr in tag.named_children:
            if attr.type == "Attribute" and text(first(attr)) == name:
                return cls._value(text(child(attr, "AttValue"))[1:-1])
        return ""

    def _statements(self, node: Node) -> Iterator[Node]:
        for part in node.named_children:
            if part.type == "content":
                yield from self._statements(part)
            elif part.type == "element":
                tag = first(part)
                if tag and text(first(tag)) in self.statement_tags:
                    yield part

    def mapper(self, document: Node) -> tuple[str, list[Node]] | None:
        # An unclosed mapper can leave its opening tag and complete statements under ERROR.
        root = document.child_by_field_name("root") or document
        tag = child(root, "STag", "EmptyElemTag")
        if not tag or text(first(tag)) != "mapper":
            return None
        namespace = self._attribute(tag, "namespace")
        statements = list(self._statements(root))
        if namespace or statements:
            return namespace, statements
        prolog = child(document, "prolog")
        doctype = child(prolog, "doctypedecl") if prolog else None
        if (
            doctype
            and text(first(doctype)) == "mapper"
            and "mybatis" in text(child(doctype, "ExternalID")).lower()
        ):
            return namespace, statements
        return None

    def definition(self, node: Node) -> Definition | None:
        tag = first(node)
        if tag and (name := self._attribute(tag, "id")):
            return Definition(name, "query", body=child(node, "content", "ETag"))
        return None

    @classmethod
    def sql_text(cls, statements: list[Node]) -> Iterator[str]:
        """Yield SQL text and CDATA inside statements, including nested dynamic elements."""
        pending = list(statements)
        while pending:
            node = pending.pop()
            if node.type == "CData":
                yield text(node)
            elif node.type == "content":
                # Adjacent XML references and character data form one text node in MyBatis.
                for is_text, parts in groupby(
                    node.named_children, lambda n: n.type in {"CharData", "CharRef", "EntityRef"}
                ):
                    if is_text:
                        yield cls._value("".join(text(part) for part in parts))
                    else:
                        pending.extend(parts)
            elif node.type in {"element", "CDSect", "ERROR"}:
                pending.extend(node.named_children)
