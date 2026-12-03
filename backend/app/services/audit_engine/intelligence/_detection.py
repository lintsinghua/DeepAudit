"""Framework conventions used for repository maps and HTTP entry points."""

import re
from pathlib import PurePosixPath

from tree_sitter import Node

from ._grammars import Xml, first, literal, target, text
from .models import ImportRecord, SymbolRecord

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "all", "any"}

# Match import names, including the package prefixes used by each ecosystem.
FRAMEWORK_IMPORTS = {
    "Flask": r"^flask(?:\.|$)",
    "FastAPI": r"^fastapi(?:\.|$)",
    "Django": r"^django(?:\.|$)",
    "Express": r"^express(?:/|$)",
    "NestJS": r"^@nestjs/",
    "Next.js": r"^next(?:/|$)",
    "Vue": r"^(?:vue(?:/|$)|@vue/)",
    "Spring Boot": r"^org\.springframework\.",
    "Gin": r"(?:^|/)gin-gonic/gin(?:/|$)",
    "Echo": r"(?:^|/)labstack/echo(?:/|$)",
    "net/http": r"^net/http(?:/|$)",
    "Laravel": r"^(?:Illuminate|Laravel)\\",
    "Symfony": r"^Symfony\\",
    "Rails": r"^(?:rails|action_controller)(?:/|$)",
    "ASP.NET": r"^(?:Microsoft\.AspNetCore|System\.Web)",
    "Actix": r"^actix_web(?:::|$)",
    "Axum": r"^axum(?:::|$)",
}
FRAMEWORK_IMPORTS = {name: re.compile(pattern, re.I) for name, pattern in FRAMEWORK_IMPORTS.items()}
NEXT_ROUTE = re.compile(r"(?:^|/)(?:app/(?:.*/)?route\.[cm]?[jt]sx?$|pages/api/.*\.[jt]sx?$)")
ANNOTATED_ROUTE = re.compile(
    r"(?:[@.#\[\s]|^)(?:route|(?:api_)?(?:get|post|put|patch|delete|head|options)|"
    r"(?:get|post|put|patch|delete|request)mapping|http(?:get|post|put|patch|delete|head|options)|"
    r"api_route)\s*(?:\(|\]|$)",
    re.I,
)


def is_entrypoint(symbol: SymbolRecord, default_export: bool = False) -> bool:
    if symbol.kind == "route" or any(ANNOTATED_ROUTE.search(d) for d in symbol.decorators):
        return True
    file = PurePosixPath(symbol.file_path)
    if symbol.kind == "module":
        return file.name == "index.php"
    if symbol.kind in {"class", "struct"}:
        return symbol.name.endswith("Controller") or any(
            "Controller" in d for d in symbol.decorators
        )
    if symbol.kind not in {"function", "method"} or symbol.name in {
        symbol.parent_name,
        "__construct",
        "__init__",
        "constructor",
        "initialize",
    }:
        return False
    return (
        (
            bool(NEXT_ROUTE.search(symbol.file_path))
            and (
                symbol.name.lower() in HTTP_METHODS
                or ("pages/api/" in symbol.file_path and default_export)
            )
        )
        or symbol.name.lower().endswith("handler")
        or symbol.name == "ServeHTTP"
        or (symbol.parent_name or "").endswith(("Controller", "Handler"))
        or any(part.lower() in {"controllers", "handlers"} for part in file.parts[:-1])
    )


def frameworks(
    path: str,
    language: str,
    imports: list[ImportRecord],
    symbols: list[SymbolRecord],
    *,
    is_mybatis_mapper: bool = False,
) -> list[str]:
    found = {
        name
        for item in imports
        for name, pattern in FRAMEWORK_IMPORTS.items()
        if pattern.search(item.imported_module)
    }
    if is_mybatis_mapper:
        found.add("MyBatis")
    if language in {"javascript", "typescript"} and NEXT_ROUTE.search(path):
        found.add("Next.js")
    if language == "vue":
        found.add("Vue")
    if language == "ruby" and (
        path.endswith("config/routes.rb")
        or any("ApplicationController" in s.signature for s in symbols)
    ):
        found.add("Rails")
    if language == "php" and not found:
        found.add("vanilla PHP")
    return sorted(found)


def registration(
    language: str, name: str, owner: str | None, args: list[Node], path: str, routers: set[str]
) -> tuple[str, str] | None:
    if not args:
        return None
    method = name.lower()
    pattern = literal(args[0])
    if (
        language == "python"
        and name in {"path", "re_path"}
        and pattern is not None
        and len(args) > 1
    ):
        return "PATH", pattern
    if (
        language == "ruby"
        and path.endswith("config/routes.rb")
        and method in HTTP_METHODS
        and pattern is not None
    ):
        return method.upper(), pattern
    if language in {"javascript", "typescript"} and method in HTTP_METHODS and owner:
        # Express also accepts router.route('/items').get(handler).
        chain = re.fullmatch(r"""[\w.]+\.route\(\s*(['"])(.*?)\1\s*\)""", owner)
        if chain:
            return method.upper(), chain[2]
    if pattern is None or not pattern.startswith("/"):
        return None
    if (language == "go" and name in {"HandleFunc", "Handle"}) or (
        language == "python" and name in {"add_url_rule", "add_api_route"}
    ):
        return "ROUTE", pattern
    if method in HTTP_METHODS and owner and len(args) >= 2:
        if language == "go" and name.isupper():
            return name, pattern
        if language in {"php", "javascript", "typescript"} and (
            owner in routers
            or re.search(r"(?:app|routes?|router|server|api)\d*$", owner, re.I)
            or any(
                a.type in {"arrow_function", "function_expression", "anonymous_function"}
                for a in args[1:]
            )
        ):
            return method.upper(), pattern
    if language == "csharp" and method.startswith("map") and method[3:] in HTTP_METHODS:
        return method[3:].upper(), pattern
    if language == "rust" and name == "route":
        return "ROUTE", pattern
    return None


def handler_targets(args: list[Node], language: str):
    """Function references passed to a router are logical calls from that endpoint."""
    for arg in args:
        if arg.type in {"argument", "value_argument"} and first(arg):
            arg = first(arg)
        if language == "rust" and arg.type == "call_expression":
            nested = arg.child_by_field_name("arguments")
            if nested and text(arg.child_by_field_name("function")).lower() in HTTP_METHODS:
                yield from handler_targets(nested.named_children, language)
        elif language == "php" and arg.type == "array_creation_expression":
            items = arg.named_children
            if len(items) == 2 and (name := literal(items[1])):
                yield name, text(items[0]).removesuffix("::class"), arg.start_point.row + 1
        elif language == "ruby" and arg.type == "pair":
            action = literal(arg.child_by_field_name("value"))
            if action and "#" in action:
                controller, name = action.split("#", 1)
                yield name, controller.title() + "Controller", arg.start_point.row + 1
        else:
            name, owner = target(arg)
            if name:
                yield name, owner, arg.start_point.row + 1


RISK_TERMS = {
    "controller": r"controller",
    "handler": r"handler",
    "auth": r"auth|jwt|bearer|permission|session",
    "middleware": r"middleware",
    "sql": r"sql|quer(?:y|ies)|database",
    "exec": r"exec|subprocess|processbuilder|system\(",
    "upload": r"upload|multipart",
    "crypto": r"crypto|hashlib|cipher|hmac|bcrypt",
    "deser": r"deserial|unserialize|pickle|objectinputstream",
    "parser": r"pars(?:e|er|ing)",
    "network": r"http|socket|webhook|fetch\(|requests\.",
}
RISK_TERMS = {name: re.compile(pattern, re.I) for name, pattern in RISK_TERMS.items()}
VUE_HTML_SINK = re.compile(
    r"(?<![\w:-])v-html\s*=|\b(?:innerHTML|dangerouslySetInnerHTML)\b|\bdocument\s*\.\s*write\s*\("
)
TEST_PATH = re.compile(
    r"(?:^|/)(?:tests?|specs?|__tests__)(?:[/._]|$)|[._](?:tests?|specs?)[._]|(?:Tests?|Spec)\."
)
PENALTY_PATH = re.compile(r"(?:^|[/_.-])(mocks?|__mocks__|vendor|third[_-]party)(?:[/_.-]|$)", re.I)


MYBATIS_INTERPOLATION = re.compile(r"(?<!\\)\$\{[^}]+\}")


def file_risk(
    path: str, source: str, has_entrypoint: bool, *, mybatis_statements: list[Node] | None = None
) -> tuple[bool, float, list[str]]:
    if path.lower().endswith(".xml"):
        # Build properties, DTD URLs and logging settings are not SQL statements.
        tags = ["sql"] if mybatis_statements else []
    else:
        evidence = path + "\n" + source
        tags = [name for name, pattern in RISK_TERMS.items() if pattern.search(evidence)]
        if path.lower().endswith(".vue") and VUE_HTML_SINK.search(source):
            tags.append("xss")
    if has_entrypoint:
        tags.append("route")
    is_test = bool(TEST_PATH.search(path))
    score = min(1.0, 0.08 * len(tags) + 0.24 * has_entrypoint)
    if mybatis_statements and any(
        MYBATIS_INTERPOLATION.search(sql, 0, sql.rfind("}") + 1)
        for sql in Xml.sql_text(mybatis_statements)
    ):
        tags.append("mybatis_sql_interpolation")
        score = max(score, 0.8)
    if is_test:
        tags.append("test")
    if match := PENALTY_PATH.search(path):
        tags.append("mock" if "mock" in match[1].lower() else "vendor")
    if is_test or match:
        score *= 0.2
    return is_test, round(score, 3), tags
