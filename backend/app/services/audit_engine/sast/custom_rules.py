"""Run a supplied static pattern or taint rule against the task's source snapshot."""

from __future__ import annotations

import json
from hashlib import sha256

import yaml

from ..blackboard.models import SastSignal
from ..intelligence.search import SandboxSearchEngine, ast_match, json_events
from ..sandbox import SandboxProtocol
from .normalizer import make_signal, normalize_semgrep
from .runner import REPORT_BYTES, SCAN_TIMEOUT, _diagnostics, check_result, run_semgrep


class CustomRuleError(ValueError):
    """The rule author can use this diagnostic to correct the submitted rule."""


def _validate(engine: str, source: str) -> None:
    try:
        document = yaml.safe_load(source)
    except yaml.YAMLError as exc:
        raise CustomRuleError(f"Invalid {engine} YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise CustomRuleError(f"Expected a {engine} YAML mapping")
    if engine == "ast_grep":
        if not all(document.get(key) for key in ("id", "language", "rule")):
            raise CustomRuleError("ast-grep YAML requires id, language and rule")
        return
    rules = document.get("rules")
    if not isinstance(rules, list) or not rules:
        raise CustomRuleError("Semgrep YAML requires a nonempty rules list")
    for rule in rules:
        if not isinstance(rule, dict) or not rule.get("id"):
            raise CustomRuleError("Each Semgrep rule requires an id")


class CustomRuleRunner:
    def __init__(self, sandbox: SandboxProtocol):
        self.sandbox = sandbox
        self.search = SandboxSearchEngine(sandbox)

    async def run_custom_rule(
        self,
        engine: str,
        rule_yaml: str | None = None,
        *,
        pattern: str | None = None,
        language: str | None = None,
        rule_id: str | None = None,
        max_results: int = 100,
    ) -> list[SastSignal]:
        if engine not in {"ast_grep", "semgrep"}:
            raise CustomRuleError(f"Unsupported custom rule engine: {engine}")
        if pattern is not None:
            if engine != "ast_grep" or rule_yaml is not None or not language:
                raise CustomRuleError("An inline pattern requires ast_grep and a language")
            rule = rule_id or "pattern-" + sha256(f"{language}|{pattern}".encode()).hexdigest()[:16]
            hits = await self.search.ast_search(pattern, language, max_results=max_results)
            return [
                make_signal(
                    engine,
                    rule,
                    hit.file_path,
                    hit.line_start,
                    hit.line_end,
                    pattern,
                    "warning",
                    snippet=hit.text,
                )
                for hit in hits
            ]
        if not rule_yaml:
            raise CustomRuleError("Supply rule_yaml or an inline ast-grep pattern")
        _validate(engine, rule_yaml)
        if max_results <= 0:
            return []
        # The content ID prevents concurrent submissions of different rules with the same
        # declared ID from changing each other's file between validation and execution.
        file_id = sha256(rule_yaml.encode()).hexdigest()
        relative = f".rules/{file_id}.yml"
        await self.sandbox.write_work_file(relative, rule_yaml)
        config = f"/work/{relative}"
        try:
            if engine == "semgrep":
                result = await run_semgrep(self.sandbox, [config], baseline=False)
                check_result(engine, result)
                report = json.loads(result.stdout)
                if errors := _diagnostics(report):
                    raise CustomRuleError("\n".join(errors))
                return normalize_semgrep(report)[:max_results]
            result = await self.sandbox.exec(
                ["ast-grep", "scan", "--rule", config, "--json=stream", "--", "/workspace"],
                workdir="/work",
                timeout=SCAN_TIMEOUT,
                max_output_bytes=REPORT_BYTES,
            )
            check_result(engine, result, (0, 1))
            if result.exit_code and not result.stdout.strip() and result.stderr.strip():
                raise CustomRuleError(result.stderr.strip())
            signals = []
            for item in json_events(result):
                match = ast_match(item)
                signals.append(
                    make_signal(
                        engine,
                        item["ruleId"],
                        match.file_path,
                        match.line_start,
                        match.line_end,
                        item.get("message"),
                        item.get("severity"),
                        snippet=match.text,
                    )
                )
                if len(signals) == max_results:
                    break
            return signals
        except RuntimeError as exc:
            raise CustomRuleError(str(exc)) from exc
