"""Read-only adapters for the task's code intelligence service."""

from dataclasses import asdict
from itertools import islice
from typing import Literal, Self

from pydantic import Field, model_validator

from ..intelligence.search import InvalidSearchRegex
from ..runtime.tool_protocol import ToolExecutionResult
from ._base import AuditTool, NonEmpty, ToolArgs


class RepoMapArgs(ToolArgs):
    directory: str = "."
    max_depth: int = Field(3, ge=0)
    top_risk_limit: int = Field(25, ge=0)
    entrypoint_limit: int = Field(25, ge=0, description="Maximum repository-wide entrypoints.")


class RepoMapTool(AuditTool[RepoMapArgs]):
    name = "repo_map"
    description = "Map a directory's languages, frameworks, subdirectories and risky files. List repository entrypoints."
    args_model = RepoMapArgs

    async def execute(self, args: RepoMapArgs) -> ToolExecutionResult:
        service = self.ctx.intelligence
        summary = asdict(service.get_repo_map(args.directory, args.max_depth, args.top_risk_limit))
        summary["entrypoints"] = [
            {
                "file_path": s.file_path,
                "name": s.qualified_name,
                "line_start": s.line_start,
                "signature": s.signature,
                "decorators": s.decorators,
            }
            for s in service.index.list_entrypoints(limit=args.entrypoint_limit)
        ]
        return await self.output(summary)


class CodeSearchArgs(ToolArgs):
    mode: Literal["rg", "fts"] = "rg"
    query: NonEmpty
    path: str = Field(".", description="File or directory for ripgrep.")
    is_regex: bool = Field(False, description="Use a regular expression with ripgrep.")
    glob: str | None = Field(None, description="Ripgrep file glob.")
    language: str | None = Field(None, description="Filter the full-text symbol index by language.")
    max_results: int = Field(50, ge=0)

    @model_validator(mode="after")
    def mode_options(self) -> Self:
        if self.mode == "rg" and self.language is not None:
            raise ValueError("language applies to fts; use a file glob with rg")
        if self.mode == "fts" and (self.path != "." or self.is_regex or self.glob is not None):
            raise ValueError("path, is_regex and glob apply to rg; fts searches indexed symbols")
        return self


class CodeSearchTool(AuditTool[CodeSearchArgs]):
    name = "code_search"
    description = (
        "Search source lines with ripgrep or ranked symbol names, signatures and comments with FTS."
    )
    args_model = CodeSearchArgs

    async def execute(self, args: CodeSearchArgs) -> ToolExecutionResult:
        options = (
            {"language": args.language}
            if args.mode == "fts"
            else {"path": args.path, "is_regex": args.is_regex, "glob": args.glob}
        )
        try:
            hits = await self.ctx.intelligence.code_search(
                args.query, args.mode, max_results=args.max_results, **options
            )
        except FileNotFoundError:
            if args.mode != "rg":
                raise
            return await self.output({
                "matches": [],
                "note": f"Path '{args.path}' does not exist in workspace. Search '.' or check repo_map for valid directories.",
            })
        except InvalidSearchRegex as exc:
            return ToolExecutionResult.failure(
                "invalid_regex",
                r"Regex syntax error; avoid unsupported escapes (e.g. \') or set is_regex=false for literal search.",
                detail=str(exc)[:400],
            )
        return await self.output(hits)


class AstSearchArgs(ToolArgs):
    pattern: NonEmpty
    language: NonEmpty
    path: str = "."
    max_results: int = Field(50, ge=0)


class AstSearchTool(AuditTool[AstSearchArgs]):
    name = "ast_search"
    description = "Match a structural ast-grep pattern in source and return locations and captures."
    args_model = AstSearchArgs

    async def execute(self, args: AstSearchArgs) -> ToolExecutionResult:
        return await self.output(await self.ctx.intelligence.ast_search(**args.model_dump()))


class ReadCodeArgs(ToolArgs):
    file_path: NonEmpty
    mode: Literal["lines", "outline", "symbol"] = "lines"
    start_line: int | None = Field(None, ge=1)
    end_line: int | None = Field(None, ge=1)
    symbol_name: str | None = None
    max_lines: int = Field(220, ge=1)

    @model_validator(mode="after")
    def check_selection(self) -> Self:
        if self.mode == "symbol" and not self.symbol_name:
            raise ValueError("symbol_name is required in symbol mode")
        if (
            self.mode == "lines"
            and self.end_line is not None
            and self.end_line < (self.start_line or 1)
        ):
            raise ValueError(f"end_line ({self.end_line}) must be at or after start_line ({self.start_line})")
        return self


class ReadCodeTool(AuditTool[ReadCodeArgs]):
    name = "read_code"
    description = (
        "Read one-based numbered source lines, a named symbol body, or a structured file outline."
    )
    args_model = ReadCodeArgs

    async def execute(self, args: ReadCodeArgs) -> ToolExecutionResult:
        start = args.start_line or 1
        last = start + args.max_lines - 1
        source = self.ctx.intelligence.read_code(
            args.file_path,
            args.mode,
            start_line=start,
            end_line=min(args.end_line or last, last),
            symbol_name=args.symbol_name,
        )
        if source is None:
            return ToolExecutionResult.failure(
                "symbol_not_found",
                "Read the outline to choose an indexed symbol.",
                file_path=args.file_path,
                symbol_name=args.symbol_name,
            )
        if isinstance(source, str):
            rows = []
            for row in islice(source.split("\n"), args.max_lines):
                if row:
                    number, _, line = row.partition(": ")
                    rows.append(f"{number:>5}| {line}")
            return await self.output("\n".join(rows))
        return await self.output(source)


class SymbolNavArgs(ToolArgs):
    action: Literal["goto_definition", "find_references", "find_implementations", "call_hierarchy"]
    symbol_name: str | None = None
    file_path: str | None = None
    line: int | None = Field(None, ge=1)
    column: int | None = Field(None, ge=1)
    direction: Literal["incoming", "outgoing", "both"] = "incoming"
    depth: int = Field(3, ge=0)
    limit: int = Field(40, ge=0)

    @model_validator(mode="after")
    def check_anchor(self) -> Self:
        if not self.symbol_name and not (self.file_path and self.line and self.column):
            raise ValueError("Supply symbol_name or a file_path, line and column")
        if (self.column is not None and self.line is None) or (
            self.line is not None and not self.file_path
        ):
            raise ValueError("A source position requires file_path and a one-based line")
        return self


class SymbolNavTool(AuditTool[SymbolNavArgs]):
    name = "symbol_nav"
    description = (
        "Locate a symbol's definitions, references, implementations or callers and callees."
    )
    args_model = SymbolNavArgs

    async def execute(self, args: SymbolNavArgs) -> ToolExecutionResult:
        return await self.output(await self.ctx.intelligence.symbol_nav(**args.model_dump()))
