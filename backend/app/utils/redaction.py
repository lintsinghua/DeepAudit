"""Credential redaction for exported reports, activity logs, and provider error messages."""

import json
import re
from typing import Any

_REDACTED = "[REDACTED]"
# Keep usage counters such as prompt_tokens and total_tokens in exported logs.
_CREDENTIAL_KEY = re.compile(
    r"(?:authorization|(?:set-)?cookie|api[-_ ]?keys?|token|(?:^|access[-_]?|refresh[-_]?)tokens|secrets?|"
    r"password|passwd|(?:private|secret|access)[-_ ]?key(?:[-_ ]?id)?|custom[-_ ]?headers|^key)$",
    re.I,
)
_PRIVATE_KEY = re.compile(
    r"-----BEGIN ([A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?)-----.*?(?:-----END \1-----|\Z)",
    re.S,
)
_URL_CREDENTIAL = re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/\s@?#]+@", re.I)
_AUTH_HEADER = re.compile(
    r"""(?i)(\b(?:proxy-)?authorization[ \t]*:[ \t]*)(?:(?:bearer|basic|token)[ \t]+[^\s,;"'\]}]+|[^\r\n]*)"""
)
_CREDENTIAL_ASSIGNMENT = re.compile(r"""(?ix)
    ((?<![a-z0-9])(?:authorization|(?:set-)?cookie|(?:[a-z0-9]+[-_]?)?api[-_ ]?key(?:\s+provided)?|
        (?:access|private|secret)[-_ ]?key(?:[-_ ]?id)?|
        (?:(?:access|refresh|auth|github|gitlab|gitea|bitbucket|gitblit)[-_]?)?token|
        password|passwd|(?:client[-_]?)?secret|key)
      \b["']? (?:[ \t]*:[ \t]*(?:str|string|bytes)[ \t]*(?==))? \s*[:=]\s*)
    (?:"(?:\\.|[^"\\])*" | '(?:\\.|[^'\\])*' | `(?:\\.|[^`\\])*` |
       (?:(?:bearer|basic|token)\s+)? (?:\[REDACTED\]|[^\s,;&}"'\]]+))
""")
_CREDENTIAL_TOKEN = re.compile(
    r"\b(?:bearer|basic)\s+[\w.+/~=-]+|"
    r"\b(?:sk[-_]|gsk_|xai-|AIza|gh[pousr]_|github_pat_|glpat-)[\w.+/=*-]+|"
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\beyJ[\w-]+\.[\w-]+\.[\w-]+",
    re.I,
)


def redact_secrets(text: str, *secrets: str | None) -> str:
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        text = text.replace(secret, _REDACTED)
    text = _PRIVATE_KEY.sub(_REDACTED, text)
    text = _URL_CREDENTIAL.sub(r"\1[REDACTED]@", text)
    text = _AUTH_HEADER.sub(r"\1[REDACTED]", text)
    text = _CREDENTIAL_ASSIGNMENT.sub(r"\1[REDACTED]", text)
    return _CREDENTIAL_TOKEN.sub(_REDACTED, text)


redact_secret_text = redact_secrets


def redact_log_value(value: Any) -> Any:
    """Return a redacted copy, preserving log structure and full-length messages."""
    if isinstance(value, dict):
        name = value.get("name")
        sensitive_header = isinstance(name, str) and _CREDENTIAL_KEY.search(name)
        return {
            redact_secrets(key): (
                _REDACTED
                if _CREDENTIAL_KEY.search(key) or (key == "value" and sensitive_header)
                else redact_log_value(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        # Headers can also be stored as [name, value] pairs.
        if len(value) == 2 and isinstance(value[0], str) and _CREDENTIAL_KEY.search(value[0]):
            return [redact_secrets(value[0]), _REDACTED]
        return [redact_log_value(item) for item in value]
    if isinstance(value, str):
        # Older tools stored their JSON arguments/results as strings.
        if value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except ValueError:
                pass
            else:
                clean = redact_log_value(parsed)
                if clean != parsed:
                    return json.dumps(clean, ensure_ascii=False)
        return redact_secrets(value)
    return value
