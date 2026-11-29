"""Compile IRIS method models to the tuple schemas of the bundled CodeQL libraries."""

from __future__ import annotations

import re
from collections import defaultdict

import yaml

from .base import MethodSpec, ProjectTaintSpec, SinkSpec, SourceSpec, language_name

LANGUAGE_IDS = {
    "c": "cpp",
    "cpp": "cpp",
    "c-cpp": "cpp",
    "csharp": "csharp",
    "go": "go",
    "ruby": "ruby",
    "java": "java-kotlin",
    "kotlin": "java-kotlin",
    "java-kotlin": "java-kotlin",
    "javascript": "javascript-typescript",
    "typescript": "javascript-typescript",
    "javascript-typescript": "javascript-typescript",
    "python": "python",
}
MODEL_PACK = "deepaudit/project-taint"
_SINK_KINDS = {
    "22": "path-injection",
    "78": "command-injection",
    "79": "html-injection",
    "89": "sql-injection",
    "90": "ldap-injection",
    "94": "code-injection",
    "113": "response-splitting",
    "117": "log-injection",
    "601": "url-redirection",
    "643": "xpath-injection",
    "918": "request-forgery",
}


def pack_language(language_id: str) -> str:
    return language_id.split("-", 1)[0]


def _sink_kind(row: SinkSpec) -> str:
    match = re.fullmatch(r"(?:CWE-)?0*(\d+)", row.cwe_id or "", re.I)
    kind = _SINK_KINDS.get(match[1]) if match else None
    if not kind:
        raise ValueError(f"no CodeQL sink kind mapped for {row.cwe_id!r}")
    return kind


def _names(row: MethodSpec) -> tuple[str, list[str]]:
    def literal(pattern: str) -> str:
        return pattern.removeprefix("^").removesuffix("$").replace(r"\.", ".").replace(r"\$", "$")

    owner = literal(row.class_pattern or "")
    method = literal(row.method_pattern)
    if method.startswith("(?:") and method.endswith(")"):
        method = method[3:-1]
    # MaD consumes concrete API names. A finite alternation produces one row per name.
    if not owner and "|" not in method:
        parts = re.split(r"::|[.#]", method)
        if len(parts) > 1:
            owner, method = method[: -len(parts[-1])].rstrip(".:#"), parts[-1]
    names = method.split("|")
    if not re.fullmatch(r"[\w.:/@$!#-]*", owner) or not all(
        re.fullmatch(r"[\w$<>]+[!?=]?", name) for name in names
    ):
        raise ValueError(
            "CodeQL MaD requires concrete owners and method names or literal alternatives"
        )
    return owner, names


def _tuple(lang: str, owner: str, method: str, access: str, kind: str) -> list:
    if lang in {"python", "javascript", "ruby"}:
        root = owner or {"python": "builtins", "javascript": "global", "ruby": "Object"}[lang]
        member = "Method" if lang == "ruby" else "Member"
        return [root, f"{member}[{method}].{access}", kind]
    if lang == "cpp":
        namespace, _, type_name = owner.rpartition("::")
    elif lang == "go":
        # An import path such as example.org/acme has dots before its last slash.
        package, dot, type_name = owner.rpartition(".")
        if dot and "/" not in type_name:
            namespace = package
        else:
            namespace, type_name = owner, ""
    else:
        namespace, _, type_name = owner.rpartition(".")
    if not owner and lang != "cpp":
        raise ValueError(f"{lang} requires a package or declaring type")
    return [namespace, type_name, bool(type_name), method, "", "", access, kind, "manual"]


def _model_rows(lang: str, row: MethodSpec) -> tuple[str, list[list]]:
    owner, methods = _names(row)
    if isinstance(row, SourceSpec):
        predicate, kinds, index = "sourceModel", [row.kind], row.param_index
    elif isinstance(row, SinkSpec):
        predicate, kinds, index = "sinkModel", [_sink_kind(row)], row.arg_index
    else:
        # Barriers are query-kind specific, including for built-in sinks.
        predicate, kinds, index = "barrierModel", list(_SINK_KINDS.values()), None
    access = "ReturnValue" if index is None or index < 0 else f"Argument[{index}]"
    return predicate, [
        _tuple(lang, owner, method, access, kind) for method in methods for kind in kinds
    ]


def compile_mad_extension_pack(
    spec: ProjectTaintSpec,
    languages: list[str] | None = None,
    *,
    warnings: list[str] | None = None,
) -> dict[str, str]:
    """Return the two pack files. A non-representable model raises or is reported to warnings."""
    spec = ProjectTaintSpec.model_validate(spec)
    rows = [*spec.sources, *spec.sinks, *spec.sanitizers]
    if languages is None:
        languages = [row.language for row in rows if row.language] or list(LANGUAGE_IDS)
    targets = {
        pack_language(LANGUAGE_IDS[name])
        for lang in languages
        if (name := language_name(lang)) in LANGUAGE_IDS
    }
    if not targets:
        raise ValueError("A CodeQL model pack requires a supported target language")
    groups = defaultdict(list)
    for row in rows:
        scope = targets
        if row.language:
            lang_id = LANGUAGE_IDS.get(language_name(row.language))
            if not lang_id:
                message = f"CodeQL model {row.name!r}: unsupported language {row.language!r}"
                if warnings is None:
                    raise ValueError(message)
                warnings.append(message)
                continue
            scope = targets & {pack_language(lang_id)}
        for lang in sorted(scope):
            try:
                predicate, data = _model_rows(lang, row)
            except ValueError as exc:
                if warnings is None:
                    raise
                warnings.append(f"CodeQL {lang} model {row.name!r}: {exc}")
                continue
            groups[(lang, predicate)].extend(data)
    manifest = {
        "name": MODEL_PACK,
        "version": "0.0.1",
        "extensionTargets": {f"codeql/{lang}-all": "*" for lang in sorted(targets)},
        "dataExtensions": ["models.yml"],
    }
    extensions = [
        {"addsTo": {"pack": f"codeql/{lang}-all", "extensible": predicate}, "data": data}
        for (lang, predicate), data in groups.items()
    ]
    return {
        "qlpack.yml": yaml.safe_dump(manifest, sort_keys=False),
        "models.yml": yaml.safe_dump({"extensions": extensions}, sort_keys=False),
    }
