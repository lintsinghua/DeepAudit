"""Convert offline scanner reports to stable, repository-relative blackboard signals."""

from __future__ import annotations

import json
import posixpath
import re
from collections import defaultdict
from collections.abc import Iterable
from hashlib import sha256
from urllib.parse import unquote, urljoin, urlsplit

from defusedxml import ElementTree

from ..blackboard.models import SastSignal

LEVELS = ("info", "low", "medium", "high", "critical")
LEVEL_ALIASES = {
    "error": "high",
    "warning": "medium",
    "warn": "medium",
    "moderate": "medium",
    "style": "low",
    "performance": "low",
    "portability": "low",
    "note": "info",
    "information": "info",
    "informational": "info",
    "hint": "info",
    "none": "info",
}
# Reports without CWE metadata still join reports where another engine supplies the CWE.
CWE_FAMILIES = {
    "CWE-89": r"\bsqli\b|\bsql[-_ .]*(?:injection|injectionable)|\bB608\b",
    "CWE-79": r"\bxss\b|cross[-_ .]*site[-_ .]*scripting",
    "CWE-918": r"\bssrf\b|server[-_ .]*side[-_ .]*request[-_ .]*forgery",
    "CWE-78": r"\b(?:os|shell)[-_ .]*command[-_ .]*injection",
    "CWE-22": r"\b(?:path|directory)[-_ .]*traversal",
}
BUCKET_LINES = 5
SOURCES_MARKER = "\nSources: "


def _json(report):
    return json.loads(report) if isinstance(report, (str, bytes)) else report


def _level(value) -> str:
    text = str(value or "").casefold()
    if text in LEVELS:
        return text
    try:
        score = float(text)
    except ValueError:
        return LEVEL_ALIASES.get(text, "info")
    if score >= 9:
        return "critical"
    if score >= 7:
        return "high"
    if score >= 4:
        return "medium"
    return "low" if score > 0 else "info"


def _cwe(value, rule: str) -> str | None:
    if isinstance(value, dict):
        value = value.get("id", value.get("cwe"))
    if isinstance(value, list):
        for entry in value:
            if cwe := _cwe(entry, ""):
                return cwe
    text = str(value or "")
    if text.isdecimal():
        return f"CWE-{int(text)}"
    if match := re.search(r"\bCWE[-_ :/]*(\d+)\b", text, re.I):
        return f"CWE-{int(match[1])}"
    return next(
        (key for key, pattern in CWE_FAMILIES.items() if re.search(pattern, rule, re.I)), None
    )


def _path(value: str) -> str:
    if value.startswith("file:"):
        value = unquote(urlsplit(value).path)
    value = posixpath.normpath(value.replace("\\", "/"))
    return value.removeprefix("/workspace/").removeprefix("./")


def _cluster(path: str, line: int, family: str) -> str:
    bucket = (line - 1) // BUCKET_LINES
    return sha256(f"{path}|{bucket}|{family}".encode()).hexdigest()


def make_signal(
    tool, rule, path, start, end, message, severity, cwe=None, snippet=""
) -> SastSignal:
    path = _path(path)
    rule = str(rule)
    cwe = _cwe(cwe, f"{rule} {message or ''}")
    line = max(1, int(start or 1))
    end = max(line, int(end or line))
    key = _cluster(path, line, cwe or rule.casefold())
    signal_id = sha256(f"{tool}|{rule}|{path}|{line}|{end}".encode()).hexdigest()
    return SastSignal(
        signal_id=signal_id,
        cluster_key=key,
        tool_name=tool,
        rule_id=rule,
        cwe_id=cwe,
        severity=_level(severity),
        file_path=path,
        line_start=line,
        line_end=end,
        message=message or rule,
        snippet=snippet or "",
    )


def normalize_semgrep(report) -> list[SastSignal]:
    signals = []
    for item in _json(report)["results"]:
        extra = item.get("extra", {})
        signals.append(
            make_signal(
                "semgrep",
                item["check_id"],
                item["path"],
                item["start"]["line"],
                item["end"]["line"],
                extra.get("message"),
                extra.get("severity"),
                extra.get("metadata", {}).get("cwe"),
                extra.get("lines", ""),
            )
        )
    return signals


def normalize_bandit(report) -> list[SastSignal]:
    signals = []
    for item in _json(report)["results"]:
        span = item.get("line_range") or [item["line_number"]]
        signals.append(
            make_signal(
                "bandit",
                item["test_id"],
                item["filename"],
                min(span),
                max(span),
                item.get("issue_text"),
                item.get("issue_severity"),
                item.get("issue_cwe"),
                item.get("code"),
            )
        )
    return signals


def normalize_gitleaks(report) -> list[SastSignal]:
    # Secret and Match can both contain the credential. Neither belongs on the blackboard.
    return [
        make_signal(
            "gitleaks",
            item["RuleID"],
            item["File"],
            item.get("StartLine"),
            item.get("EndLine"),
            item.get("Description"),
            "high",
            "CWE-798",
        )
        for item in _json(report) or ()
    ]


def normalize_osv(report) -> list[SastSignal]:
    signals = []
    for result in _json(report)["results"] or ():
        path = result["source"]["path"]
        for package in result.get("packages", ()):
            dep = package["package"]
            groups = {
                alias: group.get("max_severity")
                for group in package.get("groups", ())
                for alias in group.get("ids", ())
            }
            for vuln in package.get("vulnerabilities", ()):
                advisory = vuln["id"]
                details = vuln.get("database_specific", {})
                severity = groups.get(advisory) or details.get("severity")
                message = vuln.get("summary") or advisory
                signal = make_signal(
                    "osv-scanner", advisory, path, 1, 1,
                    f"{dep['name']} {dep.get('version', '')}: {message}", severity, details.get("cwe_ids"),
                )
                identity = json.dumps([signal.tool_name, signal.file_path, dep.get("ecosystem"),
                                       dep["name"], dep.get("version"), advisory], ensure_ascii=False)
                signal.signal_id = signal.cluster_key = sha256(identity.encode()).hexdigest()
                signals.append(signal)
    return signals


def normalize_gosec(report) -> list[SastSignal]:
    signals = []
    for item in _json(report)["Issues"] or ():
        span = str(item.get("line", "1")).split("-")
        signals.append(
            make_signal(
                "gosec",
                item["rule_id"],
                item["file"],
                span[0],
                span[-1],
                item.get("details"),
                item.get("severity"),
                item.get("cwe"),
                item.get("code"),
            )
        )
    return signals


def normalize_cppcheck(report) -> list[SastSignal]:
    signals = []
    for error in ElementTree.fromstring(report).iterfind("./errors/error"):
        location = error.find("location")
        if location is not None:
            signals.append(
                make_signal(
                    "cppcheck",
                    error.attrib["id"],
                    location.attrib["file"],
                    location.get("line"),
                    location.get("line"),
                    error.get("verbose") or error.get("msg"),
                    error.get("severity"),
                    error.get("cwe"),
                )
            )
    return signals


def normalize_phpstan(report) -> list[SastSignal]:
    return [
        make_signal(
            "phpstan",
            msg.get("identifier") or msg["message"],
            path,
            msg.get("line"),
            msg.get("line"),
            msg["message"],
            "warning",
        )
        for path, info in (_json(report)["files"] or {}).items()
        for msg in info.get("messages", ())
    ]


def _sarif_path(artifact, run):
    if "index" in artifact:
        entry = run["artifacts"][artifact["index"]].get("location", {})
        artifact = {**entry, **artifact}
    uri, base = artifact.get("uri", ""), artifact.get("uriBaseId")
    seen = set()
    while base and base not in seen:
        if base == "%SRCROOT%":
            break
        seen.add(base)
        parent = run.get("originalUriBaseIds", {}).get(base, {})
        uri = urljoin(parent.get("uri", ""), uri)
        base = parent.get("uriBaseId")
    return uri if uri.startswith("file:") else unquote(uri)


def normalize_sarif(report) -> list[SastSignal]:
    signals = []
    for run in _json(report)["runs"]:
        driver = run["tool"]["driver"]
        rules = driver.get("rules", [])
        by_id = {r["id"]: r for r in rules}
        for item in run.get("results", ()):
            index = item.get("ruleIndex", -1)
            rule = by_id.get(item.get("ruleId"), rules[index] if 0 <= index < len(rules) else {})
            rule_id = item.get("ruleId") or rule.get("id") or driver["name"]
            props = {**rule.get("properties", {}), **item.get("properties", {})}
            cwe = props.get("cwe") or props.get("tags")
            if not _cwe(cwe, ""):
                taxa = [
                    *item.get("taxa", ()),
                    *(r.get("target", {}) for r in rule.get("relationships", ())),
                ]
                cwe = next(
                    (
                        taxon.get("id")
                        for taxon in taxa
                        if taxon.get("toolComponent", {}).get("name", "").upper() == "CWE"
                    ),
                    None,
                )
            level = (
                props.get("security-severity")
                or item.get("level")
                or rule.get("defaultConfiguration", {}).get("level", "warning")
            )
            msg = item.get("message", {})
            message = (
                msg.get("text")
                or msg.get("markdown")
                or rule.get("messageStrings", {}).get(msg.get("id"), {}).get("text")
            )
            for location in item.get("locations", ()):
                physical = location.get("physicalLocation", {})
                path = _sarif_path(physical.get("artifactLocation", {}), run)
                if path:
                    region = physical.get("region", {})
                    signals.append(
                        make_signal(
                            driver["name"],
                            rule_id,
                            path,
                            region.get("startLine"),
                            region.get("endLine"),
                            message,
                            level,
                            cwe,
                            region.get("snippet", {}).get("text"),
                        )
                    )
    return signals


_NORMALIZERS = {
    "semgrep": normalize_semgrep,
    "bandit": normalize_bandit,
    "gitleaks": normalize_gitleaks,
    "osv-scanner": normalize_osv,
    "gosec": normalize_gosec,
    "cppcheck": normalize_cppcheck,
    "phpstan": normalize_phpstan,
    "sarif": normalize_sarif,
}


def normalize_report(tool_name: str, report) -> list[SastSignal]:
    return _NORMALIZERS[tool_name](report)


def _merge(group: list[SastSignal]) -> SastSignal:
    winner = min(
        group, key=lambda s: (-LEVELS.index(s.severity), s.tool_name, s.rule_id, s.signal_id)
    )
    if len(group) == 1:
        return winner
    sources = set()
    for signal in group:
        sources.add((signal.tool_name, signal.rule_id))
        _, marker, suffix = signal.message.rpartition(SOURCES_MARKER)
        if marker:
            try:
                sources.update((tool, rule) for tool, rule in json.loads(suffix))
            except (ValueError, TypeError):
                pass
    message = winner.message
    if len(sources) > 1:
        message = message.split(SOURCES_MARKER)[0] + SOURCES_MARKER + json.dumps(sorted(sources))
    return winner.model_copy(
        update={
            "line_start": group[0].line_start,
            "line_end": max(s.line_end for s in group),
            "cluster_key": group[0].cluster_key,
            "message": message,
        }
    )


def deduplicate_signals(signals: Iterable[SastSignal]) -> list[SastSignal]:
    """Merge a line bucket and any overlapping spans crossing its boundary."""
    families = defaultdict(list)
    for item in signals:
        family = item.signal_id if item.tool_name == "osv-scanner" else item.cwe_id or item.rule_id.casefold()
        families[(item.file_path, item.tool_name == "osv-scanner", family)].append(item)
    result = []
    for items in families.values():
        group = []
        last_end = 0
        for item in sorted(items, key=lambda s: (s.line_start, s.line_end, s.signal_id)):
            if group and group[-1].cluster_key != item.cluster_key and item.line_start > last_end:
                result.append(_merge(group))
                group, last_end = [], 0
            group.append(item)
            last_end = max(last_end, item.line_end)
        result.append(_merge(group))
    return sorted(result, key=lambda s: (s.file_path, s.line_start, s.cluster_key))
