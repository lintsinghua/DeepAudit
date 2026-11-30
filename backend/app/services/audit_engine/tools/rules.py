"""Static rule scans and queries against an active Layer B index."""

import sys
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Literal

import yaml
from pydantic import Field

from ..blackboard import SastSignal
from ..intelligence.search import workspace_path
from ..runtime.tool_protocol import ToolExecutionResult
from ..sast import deduplicate_signals
from ..sast.normalizer import make_signal
from ..sast.runner import SCAN_TIMEOUT
from ._base import AuditTool, NonEmpty, ToolArgs


class TaintQueryArgs(ToolArgs):
    source_pattern: NonEmpty
    sink_pattern: NonEmpty
    sanitizer_pattern: str | None = None
    max_flows: int = Field(15, ge=1)


class TaintQueryTool(AuditTool[TaintQueryArgs]):
    name = "taint_query"
    description = (
        "Query the active static data-flow index for paths between source and sink patterns."
    )
    args_model = TaintQueryArgs

    async def execute(self, args: TaintQueryArgs) -> ToolExecutionResult:
        flows = await self.ctx.taint_backend.query_flows(
            self.ctx.sandbox,
            args.source_pattern,
            args.sink_pattern,
            args.sanitizer_pattern,
            args.max_flows,
        )
        return await self.output(flows)


class CustomRuleArgs(ToolArgs):
    engine: Literal["ast_grep", "semgrep"]
    rule_content: NonEmpty = Field(
        description="Semgrep/ast-grep rule YAML, or an inline ast-grep pattern."
    )
    language: str | None = Field(None, description="Required for an inline ast-grep pattern.")
    rule_name: NonEmpty
    cwe_id: str | None = Field(
        None, description="CWE for matches without scanner-supplied classification."
    )
    path: str = Field(".", description="Report matches in this repository file or subtree.")
    record_to_blackboard: bool = True

    def runner_options(self) -> dict:
        if self.engine == "ast_grep":
            try:
                document = yaml.safe_load(self.rule_content)
            except yaml.YAMLError:
                document = None
            rule_mapping = isinstance(document, dict) and (
                {"id", "language", "rule"}.issubset(document) or self.language is None
            )
            if not rule_mapping:
                return {
                    "pattern": self.rule_content,
                    "language": self.language,
                    "rule_id": self.rule_name,
                }
        return {"rule_yaml": self.rule_content}


def _classify(signal: SastSignal, cwe_id: str | None) -> SastSignal:
    if not cwe_id or signal.cwe_id:
        return signal
    normalized = make_signal(
        signal.tool_name,
        signal.rule_id,
        signal.file_path,
        signal.line_start,
        signal.line_end,
        signal.message,
        signal.severity,
        cwe=cwe_id,
    )
    return signal.model_copy(
        update={"cwe_id": normalized.cwe_id, "cluster_key": normalized.cluster_key}
    )


class RunCustomRuleTool(AuditTool[CustomRuleArgs]):
    name = "run_custom_rule"
    description = "Scan source with a static rule, return scoped matches, and optionally record new signals and the rule."
    args_model = CustomRuleArgs
    read_only = False
    timeout_seconds = SCAN_TIMEOUT + 15

    async def _record_matches(self, matches: list[SastSignal]) -> tuple[list[str], int]:
        signal_ids = []
        added = 0
        async with self.write_lock:
            known = (await self.board.to_snapshot())["signals"]
            by_family = defaultdict(list)
            for row in known.values():
                by_family[row["file_path"], row["cwe_id"] or row["rule_id"].casefold()].append(row)
            for hit in matches:
                family = by_family[hit.file_path, hit.cwe_id or hit.rule_id.casefold()]
                prior = known.get(hit.signal_id) or next(
                    (
                        row
                        for row in family
                        if row["cluster_key"] == hit.cluster_key
                        or (row["line_start"] <= hit.line_end and hit.line_start <= row["line_end"])
                    ),
                    None,
                )
                if prior is None:
                    await self.board.add_signal(hit)
                    prior = known[hit.signal_id] = hit.model_dump()
                    family.append(prior)
                    added += 1
                # Use the stable board ID, preserving existing links and triage decisions.
                signal_ids.append(prior["signal_id"])
        return signal_ids, added

    async def execute(self, args: CustomRuleArgs) -> ToolExecutionResult:
        runner = self.ctx.custom_rule_runner
        if runner is None:
            return ToolExecutionResult.failure(
                "unavailable", "No custom rule runner is configured for this task."
            )
        try:
            path = PurePosixPath(workspace_path(args.path))
            # The runner scans the workspace. Its sandbox already bounds report bytes.
            # Do not discard matches at its default row limit before filtering by path.
            signals = await runner.run_custom_rule(
                args.engine, **args.runner_options(), max_results=sys.maxsize
            )
        except ValueError as exc:
            return ToolExecutionResult.failure("invalid_rule", str(exc), rule_name=args.rule_name)
        matches = deduplicate_signals(
            _classify(s, args.cwe_id)
            for s in signals
            if PurePosixPath(s.file_path).is_relative_to(path)
            and self.ctx.includes_file(s.file_path)
        )
        ids, added = [], 0
        if args.record_to_blackboard:
            ids, added = await self._record_matches(matches)
        result = await self.output(
            {
                "matches": matches,
                "matched_count": len(matches),
                "recorded_count": added,
                "signal_ids": ids,
            }
        )
        if args.record_to_blackboard:
            rule_ids = sorted({s.rule_id for s in matches})
            result.note = {
                "task_id": self.ctx.task_id,
                "note_type": "custom_rule",
                "note_key": args.rule_name,
                "author_agent_id": self.ctx.agent_id,
                "payload": {
                    **args.model_dump(exclude={"record_to_blackboard"}),
                    "rule_id": rule_ids[0] if len(rule_ids) == 1 else args.rule_name,
                    "rule_ids": rule_ids,
                    "matched_count": len(matches),
                    "recorded_count": added,
                    "signal_ids": ids,
                },
            }
            await self.board.add_custom_rule(result.note)
        return result
