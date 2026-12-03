"""Records returned by the local source index. Paths are repository-relative POSIX paths."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

SymbolKind = Literal[
    "function", "method", "class", "interface", "struct", "route", "module", "query"
]


@dataclass(slots=True)
class FileRecord:
    file_path: str
    language: str
    line_count: int
    byte_size: int
    sha256: str
    is_test: bool
    risk_score: float
    risk_tags: list[str]


@dataclass(slots=True)
class SymbolRecord:
    symbol_id: str
    file_path: str
    name: str
    qualified_name: str
    kind: SymbolKind
    parent_name: str | None
    signature: str
    docstring: str | None
    line_start: int
    line_end: int
    decorators: list[str]


@dataclass(slots=True)
class ImportRecord:
    file_path: str
    imported_module: str
    imported_name: str | None
    alias: str | None
    resolved_file_path: str | None
    line: int


@dataclass(slots=True)
class CallEdge:
    caller_symbol_id: str
    caller_file: str
    caller_name: str
    callee_name: str
    callee_qualifier: str | None
    resolved_callee_id: str | None
    resolved_callee_file: str | None
    line: int
    confidence: float


@dataclass(slots=True)
class CallHierarchyNode:
    symbol_id: str
    name: str
    file_path: str
    line_start: int
    incoming: list[CallHierarchyNode] = field(default_factory=list)
    outgoing: list[CallHierarchyNode] = field(default_factory=list)


@dataclass(slots=True)
class RepoMapSummary:
    total_files: int
    indexed_files: int
    total_symbols: int
    total_call_edges: int
    languages: dict[str, int]
    frameworks: list[str]
    top_directories: list[dict]
    high_risk_files: list[FileRecord]
