import os
import re

DOCS_ROOT = os.path.realpath("/srv/public_docs")
ALLOWED_HOSTS = {"status.example.com", "api.example.com", "cdn.example.com"}
FILENAME_RE = re.compile(r"^[a-zA-Z0-9_-]+\.txt$")


def parse_positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0 or value > 10_000_000:
        raise ValueError("Invalid record ID")
    return value


def resolve_safe_doc_path(filename: str) -> str:
    if not FILENAME_RE.match(filename):
        raise ValueError("Invalid filename")
    candidate = os.path.realpath(os.path.join(DOCS_ROOT, filename))
    if os.path.commonpath([DOCS_ROOT, candidate]) != DOCS_ROOT:
        raise PermissionError("Path escapes DOCS_ROOT")
    return candidate


def validate_hostname(host: str) -> str:
    if host not in ALLOWED_HOSTS:
        raise ValueError("Host not allowlisted")
    return host
