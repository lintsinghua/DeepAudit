"""Task memory, signal filtering and paginated artifact reads."""

from typing import Literal, Self

from pydantic import Field, model_validator

from ..blackboard import CustomTaintSpec, DefensePrimitive, FunctionSummary, SastSignal
from ..intelligence.search import workspace_path
from ..runtime.tool_protocol import ToolExecutionResult
from ._base import AuditTool, NonEmpty, ToolArgs

TriageStatus = Literal["pending", "confirmed", "false_positive", "duplicate", "skipped"]


class QuerySignalsArgs(ToolArgs):
    file_path: str | None = None
    cwe_id: str | None = None
    severity: str | None = None
    triage_status: TriageStatus | None = None
    tool_name: str | None = None
    offset: int = Field(0, ge=0)
    limit: int = Field(50, ge=1)


class QuerySignalsTool(AuditTool[QuerySignalsArgs]):
    name = "query_signals"
    description = (
        "Filter the task's static-analysis signals and read a page ordered by file and line."
    )
    args_model = QuerySignalsArgs

    async def execute(self, args: QuerySignalsArgs) -> ToolExecutionResult:
        filters = args.model_dump(exclude={"offset", "limit"}, exclude_none=True)
        if "file_path" in filters:
            filters["file_path"] = workspace_path(filters["file_path"])
        signals = (await self.board.to_snapshot())["signals"].values()
        matches = sorted(
            (s for s in signals if all(s[key] == value for key, value in filters.items())),
            key=lambda s: (s["file_path"], s["line_start"], s["signal_id"]),
        )
        return await self.output(
            {
                "total": len(matches),
                "offset": args.offset,
                "limit": args.limit,
                "signals": matches[args.offset : args.offset + args.limit],
            }
        )


class SignalTriage(ToolArgs):
    signal_id: NonEmpty
    triage_status: TriageStatus
    linked_finding_id: str | None = None

    def apply(self, signals: dict) -> SastSignal:
        if self.signal_id not in signals:
            raise ValueError(f"Unknown signal_id: {self.signal_id}")
        return SastSignal.model_validate(
            {**signals[self.signal_id], **self.model_dump(exclude_unset=True)}
        )


class SummaryInput(FunctionSummary):
    author_agent_id: str = Field("", description="Assigned from the calling agent.")


class ReadBlackboardArgs(ToolArgs):
    action: Literal["read_digest", "get_function_summary"]
    max_chars: int = Field(4000, ge=0)
    relevant_files: list[str] | None = None
    symbol_key: NonEmpty | None = None

    @model_validator(mode="after")
    def check_payload(self) -> Self:
        required = {
            "read_digest": (),
            "record_defense": ("defense_primitive",),
            "record_taint_spec": ("taint_spec",),
            "record_function_summary": ("function_summary",),
            "get_function_summary": ("symbol_key",),
            "update_signal_triage": ("signal_id", "triage_status"),
        }[self.action]
        for key in required:
            if getattr(self, key) is None:
                raise ValueError(f"{self.action} requires {key}")
        optional = {
            "read_digest": ("relevant_files", "max_chars"),
            "update_signal_triage": ("linked_finding_id",),
        }.get(self.action, ())
        extras = self.model_fields_set.difference(("action", *required, *optional))
        if extras:
            raise ValueError(f"Unexpected fields for {self.action}: {', '.join(sorted(extras))}")
        return self


class ArchitectBlackboardArgs(ReadBlackboardArgs):
    action: Literal["read_digest", "get_function_summary", "record_defense", "record_taint_spec"]
    defense_primitive: DefensePrimitive | None = None
    taint_spec: CustomTaintSpec | None = None


class HunterBlackboardArgs(ReadBlackboardArgs):
    action: Literal["read_digest", "get_function_summary", "record_defense", "record_function_summary", "update_signal_triage"]
    defense_primitive: DefensePrimitive | None = None
    function_summary: SummaryInput | None = None
    signal_id: NonEmpty | None = None
    triage_status: TriageStatus | None = None
    linked_finding_id: str | None = None


class BlackboardArgs(ArchitectBlackboardArgs, HunterBlackboardArgs):
    action: Literal[
        "read_digest", "get_function_summary", "record_defense", "record_taint_spec",
        "record_function_summary", "update_signal_triage",
    ]


class BlackboardOpsTool(AuditTool[BlackboardArgs]):
    name = "blackboard_ops"
    description = "Read the shared digest, record defenses or taint specs, cache function summaries, or triage a signal."
    args_model = BlackboardArgs
    read_only = False

    async def execute(self, args: BlackboardArgs) -> ToolExecutionResult:
        if args.action == "read_digest":
            return await self.output(
                await self.board.render_prompt_digest(
                    args.max_chars, relevant_files=args.relevant_files
                )
            )
        if args.action == "get_function_summary":
            return await self.output(await self.board.get_function_summary(args.symbol_key))

        async with self.write_lock:
            if args.action == "record_defense":
                await self.board.add_defense_primitive(args.defense_primitive)
            elif args.action == "record_taint_spec":
                await self.board.set_taint_spec(args.taint_spec)
            elif args.action == "record_function_summary":
                summary = args.function_summary.model_copy(
                    update={"author_agent_id": self.ctx.agent_id}
                )
                await self.board.put_function_summary(summary)
            else:
                triage = SignalTriage.model_validate(
                    args.model_dump(
                        include={"signal_id", "triage_status", "linked_finding_id"},
                        exclude_unset=True,
                    )
                )
                try:
                    signal = triage.apply((await self.board.to_snapshot())["signals"])
                except ValueError as exc:
                    return ToolExecutionResult.failure("invalid_triage", str(exc))
                await self.board.add_signal(signal)
        return ToolExecutionResult(content=f"Recorded {args.action.removeprefix('record_')}.")


class ReadArtifactArgs(ToolArgs):
    artifact_id: NonEmpty
    offset_lines: int = Field(1, ge=1, description="One-based first line to read.")
    limit_lines: int = Field(200, ge=1, le=240)


class ReadArtifactTool(AuditTool[ReadArtifactArgs]):
    name = "read_artifact"
    description = (
        "Read a page of a spilled tool result using its artifact ID and one-based line offset."
    )
    args_model = ReadArtifactArgs

    async def execute(self, args: ReadArtifactArgs) -> ToolExecutionResult:
        try:
            page = await self.board.artifacts.read_artifact(
                args.artifact_id, args.offset_lines - 1, args.limit_lines
            )
        except FileNotFoundError:
            return ToolExecutionResult.failure(
                "artifact_not_found", "Unknown artifact in this task.", artifact_id=args.artifact_id
            )
        except ValueError as exc:
            return ToolExecutionResult.failure("invalid_artifact", str(exc))
        return ToolExecutionResult(content=page)
