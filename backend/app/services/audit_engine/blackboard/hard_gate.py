import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property
from pathlib import Path
from typing import NamedTuple

from pygments.lexer import Lexer
from pygments.lexers import get_lexer_for_filename
from pygments.lexers.html import HtmlLexer
from pygments.lexers.php import PhpLexer
from pygments.lexers.special import TextLexer
from pygments.token import Comment, String
from pygments.util import ClassNotFound

from ..intelligence.languages import LANGUAGE_BY_SUFFIX, SourceExtractor
from .models import CandidateFinding

_TOKEN = re.compile(r"[\w$]+|===|!==|==|!=|<=|>=|=>|->|::|&&|\|\||\.\.\.|[^\s]")
_LAYOUT = {"(", ")", "[", "]", "{", "}", ",", ";", "..."}
_CONFIG_SUFFIXES = {
    ".yml",
    ".yaml",
    ".env",
    ".toml",
    ".json",
    ".ini",
    ".cfg",
    ".conf",
    ".xml",
    ".properties",
}
_Lexeme = tuple[bool, str]


def _lex_lines(text: str, lexer: Lexer) -> list[list[_Lexeme]]:
    """Keep string contents distinct from executable tokens and preserve source line offsets."""
    rows: list[list[_Lexeme]] = [[]]
    for _, kind, value in lexer.get_tokens_unprocessed(text + "\n"):
        comment = (
            kind in Comment and kind not in Comment.Preproc and kind not in Comment.PreprocFile
        )
        for i, fragment in enumerate(value.split("\n")):
            if i:
                rows.append([])
            if not comment and fragment:
                if kind in String:
                    rows[-1].append((True, fragment))
                else:
                    rows[-1].extend((False, token) for token in _TOKEN.findall(fragment))
    return rows


@dataclass
class _Source:
    path: Path
    lines: list[str]
    lexer: Lexer
    tokens: list[list[_Lexeme]]

    @classmethod
    def read(cls, path: Path) -> "_Source":
        text = path.read_text(encoding="utf-8-sig")
        is_vue = path.suffix.lower() == ".vue"
        try:
            lexer = get_lexer_for_filename(path.name.lower() if is_vue else path.name)
            if isinstance(lexer, PhpLexer):
                lexer = PhpLexer(startinline=True)
        except ClassNotFound:
            lexer = HtmlLexer() if is_vue else TextLexer()
        lines = text.removesuffix("\n").split("\n") if text else []
        return cls(path, lines, lexer, _lex_lines(text, lexer))

    def lex_snippet(self, snippet: str):
        yield _lex_lines(snippet, self.lexer)
        if self.path.suffix.lower() == ".vue":
            # Supply the missing context for a bare script statement or template attribute.
            for opening, closing in (("<script>", "</script>"), ("<div", ">")):
                rows = _lex_lines(f"{opening}\n{snippet}\n{closing}", self.lexer)
                yield rows[1 : 2 + snippet.count("\n")]

    @cached_property
    def symbols(self):
        language = LANGUAGE_BY_SUFFIX.get(self.path.suffix.lower())
        if language is None:
            return []
        return (
            SourceExtractor()
            .extract(self.path.name, "\n".join(self.lines).encode(), language)
            .symbols
        )


class _Match(NamedTuple):
    line_start: int
    line_end: int
    code_snippet: str


def _match_snippet(snippet: str, source: _Source, start: int, end: int) -> _Match | None:
    if not snippet.strip():
        return None
    for rows in source.lex_snippet(snippet):
        expected = [token for row in rows for token in row]
        if matched := _match_tokens(snippet, source, start, end, expected):
            return matched
    return None


def _match_tokens(
    snippet: str, source: _Source, start: int, end: int, expected: list[_Lexeme]
) -> _Match | None:
    if not any(literal or value not in _LAYOUT for literal, value in expected):
        # An entire comment or delimiter has to be quoted as an actual source line.
        window = source.lines[start:end]
        quoted = [line.strip() for line in snippet.strip().splitlines()]
        for i in range(len(window) - len(quoted) + 1):
            original = window[i : i + len(quoted)]
            if [line.strip() for line in original] == quoted:
                return _Match(start + i + 1, start + i + len(original), "\n".join(original))
        return None
    actual = []
    line_numbers = []
    for number, tokens in enumerate(source.tokens[start:end], start):
        actual.extend(tokens)
        line_numbers.extend([number] * len(tokens))
    blocks = SequenceMatcher(None, expected, actual, autojunk=False).get_matching_blocks()[:-1]
    if not blocks:
        return None
    first, last = blocks[0].b, blocks[-1].b + blocks[-1].size
    matched = sum(block.size for block in blocks)
    if 2 * matched / (len(expected) + last - first) < 0.65:
        return None

    # Punctuation alone can give a fabricated call a high token score. Require
    # agreement on identifiers, literals and operators within the matched span.
    def significant(tokens: list[_Lexeme]) -> list[_Lexeme]:
        return [t for t in tokens if t[0] or t[1] not in _LAYOUT]

    meaningful = significant(expected)
    if not meaningful or meaningful != significant(actual[first:last]):
        return None
    start, end = line_numbers[first], line_numbers[last - 1] + 1
    return _Match(start + 1, end, "\n".join(source.lines[start:end]))


def _has_symbol(symbol: str, source: _Source, start: int, end: int) -> bool:
    bare = re.split(r"::|->|[.#/]", symbol.partition("(")[0])[-1].strip()
    if not re.fullmatch(r"(?:[^\W\d]|\$)[\w$]*", bare):
        return False
    if any((False, bare) in row for row in source.tokens[start - 1 : end]):
        return True
    return any(
        s.name == bare and s.line_start <= start and end <= s.line_end for s in source.symbols
    )


def _is_config_file(path: Path) -> bool:
    name = path.name.lower()
    return (
        path.suffix.lower() in _CONFIG_SUFFIXES
        or name in {"dockerfile", "makefile", "procfile", ".env"}
        or name.startswith((".env.", "dockerfile."))
    )


class HardGateValidator:
    def __init__(self, project_root: Path):
        self.project_root = Path(project_root).resolve(strict=True)
        if not self.project_root.is_dir():
            raise NotADirectoryError(self.project_root)

    def validate(self, finding: CandidateFinding) -> tuple[bool, list[str], dict[int, str]]:
        passed, errors, matches = self.validate_aligned(finding)
        return passed, errors, {key: match.code_snippet for key, match in matches.items()}

    def validate_aligned(
        self, finding: CandidateFinding
    ) -> tuple[bool, list[str], dict[int, _Match]]:
        errors: list[str] = []
        repairs: dict[int, _Match] = {}
        files: dict[Path, _Source] = {}

        def location(name: str | None, start: int | None, end: int | None) -> Path:
            if not name or not name.strip():
                raise ValueError("missing file path")
            path = Path(name.replace("\\", "/"))
            if path.is_relative_to("/workspace") and not path.is_relative_to(self.project_root):
                path = path.relative_to("/workspace")
            resolved = (self.project_root / path).resolve(strict=True)
            if not resolved.is_relative_to(self.project_root) or not resolved.is_file():
                raise ValueError(f"{name!r} is not a project file")
            if resolved not in files:
                files[resolved] = _Source.read(resolved)
            total = len(files[resolved].lines)
            if start is None or end is None or not 1 <= start <= end <= total:
                raise ValueError(f"line range {start}..{end} is outside 1..{total} in {name}")
            return resolved

        primary = None
        try:
            primary = location(finding.file_path, finding.line_start, finding.line_end)
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(f"Primary location: {exc}")
        if not finding.evidence_chain:
            errors.append("Evidence chain is empty")
        primary_covered = False
        for step in finding.evidence_chain:
            label = f"Step {step.step} ({step.file_path}:{step.line_start})"
            try:
                path = location(step.file_path, step.line_start, step.line_end)
            except (OSError, ValueError, RuntimeError) as exc:
                errors.append(f"{label}: {exc}")
                continue
            source = files[path]
            config = _is_config_file(path)
            start, end = step.line_start - 1, step.line_end
            matched = _match_snippet(step.code_snippet, source, start, end)
            if matched is None and not config:
                matched = _match_snippet(step.code_snippet, source, max(0, start - 3), end + 3)
            if matched is None or (
                config and step.code_snippet.strip() not in matched.code_snippet
            ):
                errors.append(f"{label}: snippet does not match the cited source")
                continue
            if (
                path == primary
                and matched.line_start <= finding.line_end
                and matched.line_end >= finding.line_start
            ):
                primary_covered = True
            if matched != (step.line_start, step.line_end, step.code_snippet):
                repairs[step.step] = matched
            if (
                not config
                and step.symbol is not None
                and not _has_symbol(step.symbol, source, matched.line_start, matched.line_end)
            ):
                errors.append(
                    f"{label}: symbol {step.symbol!r} does not match the located evidence"
                )
        if primary and finding.evidence_chain and not primary_covered:
            errors.append("Primary location is not covered by an evidence step")
        finding.hard_gate_passed = not errors
        finding.hard_gate_errors = errors.copy()
        return finding.hard_gate_passed, errors, repairs
