"""File types accepted by repository and archive scans."""

from functools import cache

from app.core import config

LANGUAGE_MAP = {
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".py": "python",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".cpp": "cpp",
    ".c": "cpp",
    ".h": "cpp",
    ".cc": "cpp",
    ".hh": "cpp",
    ".cs": "csharp",
    ".php": "php",
    ".rb": "ruby",
    ".kt": "kotlin",
    ".swift": "swift",
    ".sql": "sql",
    ".sh": "shell",
    ".json": "json",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".vue": "vue",
    ".svelte": "svelte",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".kts": "kotlin",
    ".hpp": "cpp",
    ".cxx": "cpp",
    ".hxx": "cpp",
    ".html": "html",
    ".htm": "html",
    ".toml": "toml",
    ".properties": "properties",
    ".gradle": "groovy",
    ".xml": "xml",
}
DEFAULT_TEXT_EXTENSIONS = tuple(LANGUAGE_MAP)


@cache
def _configured_extensions(extra: str) -> list[str]:
    extensions = dict.fromkeys(DEFAULT_TEXT_EXTENSIONS)
    for item in extra.split(","):
        suffix = item.strip().lower().lstrip(".")
        if suffix:
            extensions["." + suffix] = None
    return list(extensions)


# Existing scanner callers can inspect or extend the startup allowlist in place.
TEXT_EXTENSIONS = _configured_extensions(config.settings.SCAN_EXTRA_EXTENSIONS)


def get_text_extensions() -> tuple[str, ...]:
    return tuple(_configured_extensions(config.settings.SCAN_EXTRA_EXTENSIONS))


def is_text_file(path: str) -> bool:
    return path.lower().endswith(get_text_extensions())


def get_language_from_path(path: str) -> str:
    _, dot, suffix = path.rpartition(".")
    return LANGUAGE_MAP.get(dot + suffix.lower(), "text")
