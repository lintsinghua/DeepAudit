"""Repository-relative, one-based search results from the task sandbox."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from ..sandbox import ExecResult, SandboxProtocol
from .indexer import EXCLUDE_DIRS, excluded_path, normalized_exclude_patterns

AST_LANGUAGES = {
    "python": "python",
    "javascript": "javascript",
    "typescript": "typescript",
    "tsx": "tsx",
    "java": "java",
    "kotlin": "kotlin",
    "go": "go",
    "php": "php",
    "c": "c",
    "cpp": "cpp",
    "csharp": "csharp",
    "ruby": "ruby",
    "rust": "rust",
}
EXCLUDE_GLOBS = tuple(f"!{name}" for name in sorted(EXCLUDE_DIRS)) + ("!*.min.js",)
SEARCH_OUTPUT_BYTES = 4 * 1024 * 1024


class InvalidSearchRegex(ValueError):
    """A pattern rejected by ripgrep's selected regex engine."""


@dataclass(slots=True)
class SearchHit:
    file_path: str
    line: int
    column: int
    text: str
    context_before: list[str]
    context_after: list[str]


@dataclass(slots=True)
class AstMatch:
    file_path: str
    line_start: int
    line_end: int
    column_start: int
    text: str
    metavariables: dict[str, str | list[str]]


def workspace_path(path: str) -> str:
    """Accept repository-relative paths and absolute paths under /workspace."""
    parsed = PurePosixPath(path)
    if ".." in parsed.parts or "\0" in path or "\\" in path or PureWindowsPath(path).drive:
        raise ValueError("Expected a path inside /workspace")
    if parsed.is_absolute():
        parsed = parsed.relative_to("/workspace")
    return parsed.as_posix()


async def checked_search_path(sandbox: SandboxProtocol, path: str) -> str:
    relative = workspace_path(path)
    if relative == ".":
        return "."
    exists = await sandbox.exec(["test", "-e", f"./{relative}"])
    if exists.timed_out or exists.exit_code not in (0, 1):
        raise RuntimeError(exists.stderr.strip() or "Could not check workspace path")
    if exists.exit_code == 1:
        raise FileNotFoundError(relative)
    # A shared volume can contain symlinks, including in an explicitly requested directory.
    resolved = await sandbox.exec(["realpath", ".", f"./{relative}"])
    root, _, resolved_path = resolved.stdout.partition("\n")
    if resolved.exit_code or resolved_path.removesuffix("\n") != f"{root}/{relative}":
        raise ValueError(f"Expected a non-symlink workspace path: {relative}")
    return f"./{relative}"


async def workspace_files(
    sandbox: SandboxProtocol,
    exclude_dirs: Collection[str] = EXCLUDE_DIRS,
    *,
    timeout: float = 60,
) -> list[str]:
    """List in-scope paths once for sandbox-only language and manifest detection."""
    cmd = ["rg", "--files", "--hidden", "--null", "--no-config", "--no-require-git"]
    for name in sorted({*exclude_dirs, "*.min.js"}):
        cmd.extend(["--glob", f"!{name}"])
    result = await sandbox.exec(cmd, timeout=timeout, max_output_bytes=16 * 1024 * 1024)
    if result.truncated or result.timed_out or result.exit_code not in (0, 1):
        raise RuntimeError(
            result.stderr.strip() or "Could not read the complete workspace inventory"
        )
    return result.stdout.rstrip("\0").split("\0") if result.stdout else []


def json_events(result: ExecResult) -> Iterator[dict]:
    """Decode complete NDJSON records even when the sandbox bounded the output."""
    data = result.stdout
    if result.truncated and not data.endswith("\n"):
        data = data.rpartition("\n")[0]
    for line in data.split("\n"):
        if line.strip():
            yield json.loads(line)


def _rg_bytes(field: dict) -> bytes:
    return field["text"].encode() if "text" in field else base64.b64decode(field["bytes"])


def _context(lines: dict[int, str], start: int, step: int, count: int) -> list[str]:
    result = []
    for distance in range(1, count + 1):
        line = start + step * distance
        if line not in lines:
            break
        result.append(lines[line])
    return result[::-1] if step < 0 else result


def _rg_hits(result: ExecResult, limit: int, context: int, excluded: Callable[[str], bool]) -> list[SearchHit]:
    lines: dict[str, dict[int, str]] = {}
    matches = []
    for event in json_events(result):
        if event["type"] not in {"context", "match"}:
            continue
        item = event["data"]
        path = workspace_path(_rg_bytes(item["path"]).decode(errors="replace"))
        # A native glob's '*' stops at directory boundaries; the index's fnmatch does not.
        if path not in lines and excluded(path):
            continue
        line = item["line_number"]
        raw = _rg_bytes(item["lines"]).removesuffix(b"\n").removesuffix(b"\r")
        lines.setdefault(path, {})[line] = raw.decode(errors="replace")
        for submatch in item.get("submatches", ()):
            if event["type"] == "match" and len(matches) < limit:
                column = len(raw[: submatch["start"]].decode(errors="replace")) + 1
                matches.append((path, line, column))
    return [
        SearchHit(
            path,
            line,
            column,
            lines[path][line],
            _context(lines[path], line, -1, context),
            _context(lines[path], line, 1, context),
        )
        for path, line, column in matches
    ]


def ast_match(item: dict) -> AstMatch:
    start, end = item["range"]["start"], item["range"]["end"]
    captures = item.get("metaVariables", {})
    variables = {key: node["text"] for key, node in captures.get("single", {}).items()}
    variables.update(
        (key, [node["text"] for node in nodes]) for key, nodes in captures.get("multi", {}).items()
    )
    return AstMatch(
        workspace_path(item["file"]),
        start["line"] + 1,
        max(start["line"] + 1, end["line"] + int(end["column"] > 0)),
        start["column"] + 1,
        item["text"],
        variables,
    )


class SandboxSearchEngine:
    def __init__(self, sandbox: SandboxProtocol, exclude_patterns: Collection[str] = ()):
        self.sandbox = sandbox
        self.exclude_patterns = normalized_exclude_patterns(exclude_patterns)
        self.exclude_globs = (*EXCLUDE_GLOBS, *(f"!{pattern}" for pattern in self.exclude_patterns))

    def _excluded(self, relative: str) -> bool:
        path = PurePosixPath(relative)
        return any(excluded_path(p.as_posix(), self.exclude_patterns) for p in (path, *path.parents))

    async def rg_search(
        self,
        query: str,
        path: str = ".",
        is_regex: bool = False,
        case_sensitive: bool = False,
        glob: str | None = None,
        max_results: int = 100,
        context_lines: int = 1,
    ) -> list[SearchHit]:
        if context_lines < 0:
            raise ValueError("context_lines must be nonnegative")
        relative = workspace_path(path)
        if max_results <= 0 or self._excluded(relative):
            return []
        path = await checked_search_path(self.sandbox, relative)
        cmd = [
            "rg",
            "--json",
            "--no-config",
            "--no-require-git",
            "--context",
            str(context_lines),
            "--max-count",
            str(max_results),
            "--case-sensitive" if case_sensitive else "--ignore-case",
        ]
        if not is_regex:
            cmd.append("--fixed-strings")
        if glob:
            cmd.extend(["--glob", glob])
        for excluded in self.exclude_globs:
            cmd.extend(["--glob", excluded])
        cmd.extend(["-e", query, "--", path])
        result = await self.sandbox.exec(cmd, max_output_bytes=SEARCH_OUTPUT_BYTES)
        if (is_regex and not result.timed_out and result.exit_code == 2
                and "unrecognized escape sequence" in result.stderr.lower()):
            cleaned_query = re.sub(r"\\(['\"/])", r"\1", query)
            if cleaned_query != query:
                cmd[-3] = cleaned_query
                result = await self.sandbox.exec(cmd, max_output_bytes=SEARCH_OUTPUT_BYTES)
        if (is_regex and not result.timed_out and result.exit_code == 2
                and any(hint in result.stderr.lower() for hint in ("look-around", "not supported", "pcre2"))):
            result = await self.sandbox.exec(["rg", "--pcre2", *cmd[1:]], max_output_bytes=SEARCH_OUTPUT_BYTES)
        if result.timed_out or result.exit_code not in (0, 1):
            if is_regex and any(error in result.stderr.lower() for error in ("regex parse error", "pcre2: error compiling")):
                raise InvalidSearchRegex(result.stderr)
            raise RuntimeError(result.stderr.strip() or "ripgrep search failed")
        hits = _rg_hits(result, max_results, context_lines, self._excluded)
        if result.truncated and len(hits) < max_results:
            raise ValueError("ripgrep output exceeded the sandbox limit; narrow the search")
        return hits

    async def ast_search(
        self,
        pattern: str,
        language: str,
        path: str = ".",
        max_results: int = 100,
    ) -> list[AstMatch]:
        relative = workspace_path(path)
        if max_results <= 0 or self._excluded(relative):
            return []
        lang = AST_LANGUAGES.get(language.casefold())
        if lang is None:
            raise ValueError(f"Unsupported ast-grep language: {language}")
        path = await checked_search_path(self.sandbox, relative)
        cmd = ["ast-grep", "run", f"--pattern={pattern}", "--lang", lang, "--json=stream"]
        for excluded in self.exclude_globs:
            cmd.extend(["--globs", excluded])
        result = await self.sandbox.exec([*cmd, "--", path], max_output_bytes=SEARCH_OUTPUT_BYTES)
        if result.timed_out or result.exit_code not in (0, 1):
            raise ValueError(result.stderr.strip() or "ast-grep search failed")
        hits = []
        for item in json_events(result):
            hit = ast_match(item)
            if self._excluded(hit.file_path):
                continue
            hits.append(hit)
            if len(hits) == max_results:
                break
        if result.truncated and len(hits) < max_results:
            raise ValueError("ast-grep output exceeded the sandbox limit; narrow the search")
        return hits
