"""Layer A façade. The caller owns the built index and the persistent sandbox."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import asdict
from pathlib import PurePosixPath

from ..sandbox import SandboxProtocol
from ._resolution import family
from .indexer import CodeIndex
from .languages import LANGUAGE_BY_SUFFIX
from .lsp_bridge import LSPBridge, uri_path
from .models import RepoMapSummary, SymbolRecord
from .search import AstMatch, SandboxSearchEngine, SearchHit, workspace_path

NAV_ACTIONS = {"goto_definition", "find_references", "find_implementations", "call_hierarchy"}


class CodeIntelligenceService:
    """Index reads are synchronous. Sandbox searches, navigation and shutdown are asynchronous."""

    def __init__(self, index: CodeIndex, sandbox: SandboxProtocol, *, lsp: LSPBridge | None = None,
                 exclude_patterns: Collection[str] = ()):
        self.index = index
        self.search = SandboxSearchEngine(sandbox, exclude_patterns)
        languages = index.get_repo_map().languages
        ranked = sorted(languages, key=lambda lang: (-languages[lang], lang))
        self.lsp = lsp or LSPBridge(sandbox, primary_languages=ranked)

    def get_repo_map(
        self, directory: str = ".", max_depth: int = 3, top_risk_limit: int = 25
    ) -> RepoMapSummary:
        return self.index.get_repo_map(workspace_path(directory), max_depth, top_risk_limit)

    def get_file_outline(self, file_path: str) -> list[SymbolRecord]:
        return self.index.get_file_outline(workspace_path(file_path))

    def _source(self, path: str) -> str:
        data = self.index._content(self.index.repo_root / workspace_path(path))
        if data is None:
            raise ValueError(f"Expected a readable, confined repository text file: {path}")
        return data.decode("utf-8", "replace")

    def read_code(
        self,
        file_path: str,
        mode: str = "lines",
        *,
        start_line: int = 1,
        end_line: int | None = None,
        symbol_name: str | None = None,
    ) -> str | list[SymbolRecord] | None:
        path = workspace_path(file_path)
        if mode == "outline":
            return self.get_file_outline(path)
        if mode == "symbol":
            if not symbol_name:
                raise ValueError("symbol_name is required for a symbol read")
            symbol = self.index.read_symbol(symbol_name, path)
            return symbol[1] if symbol else None
        if mode != "lines":
            raise ValueError(f"Unknown read mode: {mode}")
        if start_line < 1 or (end_line is not None and end_line < start_line):
            raise ValueError("Expected a one-based inclusive line range")
        lines = self._source(path).split("\n")
        if not lines[-1]:
            lines.pop()
        return "\n".join(
            f"{i}: {text.rstrip(chr(13))}"
            for i, text in enumerate(lines[start_line - 1 : end_line], start_line)
        )

    async def code_search(
        self,
        query: str,
        mode: str = "rg",
        *,
        max_results: int = 100,
        **options,
    ) -> list[SearchHit] | list[SymbolRecord]:
        if mode == "rg":
            return await self.search.rg_search(query, max_results=max_results, **options)
        if mode == "fts":
            return await self.index.read_in_thread(CodeIndex.fts_search, query, limit=max_results, **options)
        raise ValueError(f"Unknown search mode: {mode}")

    async def ast_search(
        self, pattern: str, language: str, path: str = ".", max_results: int = 100
    ) -> list[AstMatch]:
        return await self.search.ast_search(pattern, language, path, max_results)

    def _anchor(self, path, name, line, column):
        """Recover the missing half of a name/position pair for either navigation backend."""
        lines = self._source(path).split("\n")
        if line is not None and not 1 <= line <= len(lines):
            raise ValueError("Line outside the source file")
        if column is not None:
            if line is None or not 1 <= column <= len(lines[line - 1]) + 1:
                raise ValueError("Column outside the source line")
            if not name:
                for match in re.finditer(r"[\w$]+", lines[line - 1]):
                    if match.start() <= column - 1 < match.end():
                        name = match.group()
                        break
            return name, line, column
        if not name:
            raise ValueError("Navigation needs a symbol name or a line and column")
        local = next(
            (
                s
                for s in self.get_file_outline(path)
                if name in (s.name, s.qualified_name, s.symbol_id)
            ),
            None,
        )
        word = local.name if local else name.rsplit(".", 1)[-1]
        token = re.compile(r"(?<![\w$])" + re.escape(word) + r"(?![\w$])")
        if line is not None:
            rows = (line,)
        elif local:
            rows = range(local.line_start, local.line_end + 1)
        else:
            rows = range(1, len(lines) + 1)
        for row in rows:
            if row <= len(lines) and (match := token.search(lines[row - 1])):
                return name, row, match.start() + 1
        return name, None, None

    def _locations(self, response, action: str, limit: int):
        result = []
        enriched = False
        outlines = {}
        for item in response if isinstance(response, list) else [response]:
            path = uri_path(item.get("targetUri") or item.get("uri", ""))
            span = item.get("targetSelectionRange") or item.get("range")
            if path is None or not span:
                continue
            start, end = span["start"], span["end"]
            line = start["line"] + 1
            location = {
                "file_path": path,
                "line_start": line,
                "line_end": max(line, end["line"] + int(end["character"] > 0)),
                "column_utf16": start["character"] + 1,
            }
            if path not in outlines:
                outlines[path] = self.get_file_outline(path)
            owner = min(
                (s for s in outlines[path] if s.line_start <= line <= s.line_end),
                key=lambda s: s.line_end - s.line_start,
                default=None,
            )
            if owner:
                if action == "find_references":
                    location.update(caller_symbol_id=owner.symbol_id, caller_name=owner.name)
                else:
                    location.update(
                        symbol_id=owner.symbol_id, name=owner.name, signature=owner.signature
                    )
                enriched = True
            result.append(location)
            if len(result) >= limit:
                break
        return enriched, result

    async def _implementations(self, path, definitions, limit):
        if not definitions:
            return []
        target = definitions[0]
        language = LANGUAGE_BY_SUFFIX.get(PurePosixPath(path or target.file_path).suffix.lower())
        if target.kind in {"class", "interface", "struct"}:
            # Type headers and base lists are already in the FTS signature index.
            base = re.compile(r"\b" + re.escape(target.name) + r"\b")
            return [
                asdict(s)
                for s in await self.code_search(target.name, "fts", language=language, max_results=max(100, limit))
                if s.kind in {"class", "struct"}
                and s.name != target.name
                and base.search(s.signature)
            ][:limit]
        # The index tracks declarations separately from concrete bodies. Overloads
        # and same-named methods are candidates until a language server resolves types.
        rows = self.index._db.execute(
            "SELECT symbol_id FROM symbols WHERE name=? AND family=? AND NOT is_declaration "
            "AND kind IN ('function', 'method') ORDER BY file_path, line_start LIMIT ?",
            (target.name, family(language or ""), limit),
        )
        ids = {row[0] for row in rows}
        return [
            {**asdict(s), "match_kind": "implementation_candidate"}
            for s in self.index.goto_definition(target.name, path)
            if s.symbol_id in ids
        ]

    async def symbol_nav(
        self,
        action: str,
        symbol_name: str | None = None,
        *,
        file_path: str | None = None,
        line: int | None = None,
        column: int | None = None,
        qualifier: str | None = None,
        direction: str = "both",
        depth: int = 1,
        limit: int = 80,
    ) -> dict:
        """Return backend_used and results (a tree for hierarchy, a list for other actions)."""
        if action not in NAV_ACTIONS:
            raise ValueError(f"Unknown navigation action: {action}")
        if limit < 1:
            return {
                "backend_used": "tree_sitter",
                "results": {} if action == "call_hierarchy" else [],
            }
        path = workspace_path(file_path) if file_path is not None else None
        if path:
            symbol_name, line, column = self._anchor(path, symbol_name, line, column)
        if path and line and column:
            if action == "call_hierarchy":
                tree = await self.lsp.call_hierarchy(
                    path, line, column, direction=direction, depth=depth, max_nodes=limit
                )
                if tree:
                    return {"backend_used": "lsp", "results": tree}
            else:
                response = await getattr(self.lsp, action)(path, line, column)
                if response:
                    enriched, locations = self._locations(response, action, limit)
                    if locations:
                        return {
                            "backend_used": "hybrid" if enriched else "lsp",
                            "results": locations,
                        }
        definitions = self.index.goto_definition(symbol_name or "", path, qualifier)
        target = definitions[0] if definitions else None
        if action == "goto_definition":
            result = [asdict(s) for s in definitions[:limit]]
        elif action == "find_implementations":
            result = await self._implementations(path, definitions, limit)
        elif action == "call_hierarchy":
            result = self.index.get_call_hierarchy(
                target.symbol_id if target else symbol_name or "",
                direction=direction,
                depth=depth,
                max_nodes=limit,
            )
        else:
            edges = self.index.find_references(
                target.name if target else symbol_name or "",
                target.file_path if target and path else None,
                limit=limit,
            )
            result = [
                {**asdict(e), "file_path": e.caller_file, "line_start": e.line, "line_end": e.line}
                for e in edges
            ]
        return {"backend_used": "tree_sitter", "results": result}

    async def close(self) -> None:
        await self.lsp.close()
