"""Shared conventions for task-scoped audit tools."""

import asyncio
from typing import TYPE_CHECKING, Annotated, Any
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, Field
from pydantic_core import to_json

from ..blackboard import AuditBlackboard
from ..blackboard.artifacts import MAX_INLINE_CHARS
from ..runtime.tool_protocol import Args, BaseAuditTool, ToolExecutionResult

if TYPE_CHECKING:
    from .registry import AuditToolContext


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


NonEmpty = Annotated[str, Field(min_length=1)]

# Different role contexts share a board. Serialize compound read/modify/write
# operations across their tool instances while using the store's public methods.
_write_locks: WeakKeyDictionary[AuditBlackboard, asyncio.Lock] = WeakKeyDictionary()


class AuditTool(BaseAuditTool[Args]):
    def __init__(self, ctx: "AuditToolContext"):
        self.ctx = ctx
        if (timeout := getattr(ctx, "tool_timeout_seconds", None)) is not None:
            self.set_timeout(timeout)

    @property
    def board(self) -> AuditBlackboard:
        return self.ctx.blackboard

    @property
    def write_lock(self) -> asyncio.Lock:
        return _write_locks.setdefault(self.board, asyncio.Lock())

    async def output(self, value: Any) -> ToolExecutionResult:
        if isinstance(value, str):
            content = value
        else:
            compact = to_json(value).decode()
            content = compact if len(compact) <= MAX_INLINE_CHARS else to_json(value, indent=2).decode()
        saved = await self.board.artifacts.store_output(content)
        if saved.artifact_id:
            content = to_json(
                {
                    "artifact_id": saved.artifact_id,
                    "total_lines": saved.total_lines,
                    "total_chars": saved.total_chars,
                    "preview": saved.preview,
                }
            ).decode()
        return ToolExecutionResult(content=content)
