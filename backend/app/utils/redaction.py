"""Mask credentials in display text without truncating or reflowing source code."""

import re


_CREDENTIAL_FIELD = re.compile(r"""(?ix)
    ((?:\bauthorization|\b(?:set-)?cookie|\bkey|api[-_ ]?key(?:\s+provided)?|
        (?:access|private)[-_]?key(?:[-_]?id)?|token|password|passwd|secret(?:[-_]?key)?)
      \b["']? (?:[ \t]*:[ \t]*(?:str|string|bytes)[ \t]*(?==))? \s*[:=]\s*)
    (?:"(?:\\.|[^"\\])*" | '(?:\\.|[^'\\])*' | `(?:\\.|[^`\\])*` |
       (?:(?:bearer|basic|token)\s+)? (?:\[REDACTED\]|[^\s,;&}"'\]]+))
""")
_CREDENTIAL_TOKEN = re.compile(
    r"\b(?:bearer|basic)\s+[\w.+/~=-]+|"
    r"\b(?:sk[-_]|gsk_|xai-|AIza|gh[pousr]_|github_pat_|glpat-)[\w.+/=*-]+|"
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\beyJ[\w-]+\.[\w-]+\.[\w-]+", re.I,
)


def redact_secrets(text: str, *secrets: str | None) -> str:
    for secret in sorted({s for s in secrets if s}, key=len, reverse=True):
        text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----.*?(?:-----END \1-----|\Z)",
                  "[REDACTED]", text, flags=re.S)
    text = re.sub(r"(\b[a-z][a-z0-9+.-]*://)[^/\s@?#]+@", r"\1[REDACTED]@", text, flags=re.I)
    text = _CREDENTIAL_FIELD.sub(r"\1[REDACTED]", text)
    return _CREDENTIAL_TOKEN.sub("[REDACTED]", text)
