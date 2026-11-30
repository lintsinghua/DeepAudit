"""A stable prompt prefix, bounded tool previews and recoverable history compaction."""

import json
import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from uuid import uuid4

from pydantic import BaseModel, Field

from app.services.llm.tokenizer import TokenEstimator
from .tool_protocol import BaseAuditTool, ToolExecutionResult

SpillArtifact = Callable[[str, str, str], Awaitable[str]]
ReadArtifact = Callable[[str, int, int], Awaitable[str]]


def _references(content: str) -> str:
    """Keep source locations, qualified symbols and structured identifiers in the summary."""
    refs = dict.fromkeys(re.findall(
        r"(?<![\w.@/-])/?(?:[\w.@-]+/)+[\w.@-]+(?::\d+(?:-\d+)?)?|\b[\w-]+\.[\w.-]+(?::\d+)?"
        r"|\b\w+(?:::\w+)+|\b[A-Za-z]\w*_[A-Za-z]\w*|\b[A-Z][a-z][a-z0-9_]*[A-Z]\w*",
        content,
    ))
    for match in re.finditer(r"(?:\b(?:def|class|function|symbol|artifact(?:_id)?)\s*[:=]?\s+)"
                             r"([\w.:-]+)", content):
        refs[match[1]] = None
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        return ", ".join(refs)

    def visit(value, key=""):
        if isinstance(value, dict):
            for child_key, item in value.items():
                visit(item, child_key)
        elif isinstance(value, list):
            for item in value:
                visit(item, key)
        elif isinstance(value, str) and (
            key in {"id", "file", "path", "symbol", "name", "function", "method", "class", "artifact"}
            or key.endswith(("_id", "_path", "_name", "symbols", "paths"))
        ):
            refs[" ".join(value.splitlines())] = None

    visit(data)
    return ", ".join(refs)


class ArtifactPage(BaseModel):
    artifact_id: str
    offset: int = Field(0, ge=0, description="Zero-based character offset")
    limit: int = Field(1000, ge=1, le=6000, description="Maximum number of characters")


class _ReadArtifact(BaseAuditTool[ArtifactPage]):
    name = "read_artifact"
    description = "Read a page of saved tool output by artifact ID and character offset."
    args_model = ArtifactPage

    def __init__(self, context: "ContextManager"):
        self.context = context

    async def execute(self, args: ArtifactPage) -> ToolExecutionResult:
        limit = min(args.limit, self.context.max_inline_chars)
        text = await self.context.read_artifact(args.artifact_id, args.offset, limit)
        lines = text[:limit].splitlines(keepends=True)
        return ToolExecutionResult(content="".join(lines[:self.context.max_inline_lines]))


class ContextManager:
    def __init__(self, system_prompt: str, initial_task_msg: str, *, max_context_tokens: int = 100_000,
                 recent_turns: int = 4, max_inline_chars: int = 6000, max_inline_lines: int = 120,
                 spill_artifact: SpillArtifact | None = None, read_artifact: ReadArtifact | None = None):
        if min(max_context_tokens, max_inline_chars, max_inline_lines) < 1 or recent_turns < 0:
            raise ValueError("Invalid context limits")
        self.messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": initial_task_msg}]
        self.max_context_tokens = max_context_tokens
        self.recent_turns = recent_turns
        self.max_inline_chars = max_inline_chars
        self.max_inline_lines = max_inline_lines
        self._spill = spill_artifact
        self._read = read_artifact
        self._local_artifacts: dict[str, str] = {}
        self._protected: set[int] = set()
        self._summaries: dict[int, str] = {}
        self.artifact_reader = _ReadArtifact(self)

    async def read_artifact(self, artifact_id: str, offset: int, limit: int) -> str:
        if artifact_id in self._local_artifacts:
            return self._local_artifacts[artifact_id][offset:offset + limit]
        if self._read is not None:
            return await self._read(artifact_id, offset, limit)
        raise KeyError(f"Unknown artifact {artifact_id}")

    async def _save(self, name: str, call_id: str, content: str) -> str:
        if self._spill is not None:
            handle = await self._spill(name, call_id, content)
            if not isinstance(handle, str) or not handle:
                raise ValueError("spill_artifact must return an artifact ID")
        else:
            handle = call_id if call_id not in self._local_artifacts else uuid4().hex
        if self._spill is None or self._read is None:
            # A standalone runner keeps its readable artifacts with its task checkpoint.
            self._local_artifacts[handle] = content
        return handle

    async def append_tool_result(self, name: str, call_id: str, content: str, *, preserve: bool = False) -> None:
        index = len(self.messages)
        size = len(content)
        lines = content.count("\n") + content.count("\r") - content.count("\r\n")
        lines += int(bool(content) and not content.endswith(("\n", "\r")))
        if size > self.max_inline_chars or lines > self.max_inline_lines:
            handle = await self._save(name, call_id, content)
            stats = f"{size} chars, {lines} lines. read_artifact(artifact_id={json.dumps(handle)})"
            self._summaries[index] = f"{stats} {_references(content)}".rstrip()
            preview = content[:min(self.max_inline_chars, 1000)].splitlines()[:min(self.max_inline_lines, 12)]
            content = "\n".join(preview) + "\n[" + stats + "]"
        self.messages.append({"role": "tool", "name": name, "tool_call_id": call_id, "content": content})
        if preserve or name in {
            "submit_artifact", "submit_candidate_finding", "complete_slice", "record_note", "submit_finding",
        }:
            self._protected.add(index)

    async def compact(self, *, model: str = "gpt-4", tools: list[dict] | None = None) -> None:
        if TokenEstimator.estimate_messages_tokens(self.messages, model, tools) <= self.max_context_tokens * 0.72:
            return
        turns = [i for i, m in enumerate(self.messages) if m["role"] == "assistant"]
        if len(turns) <= self.recent_turns:
            return
        end = turns[-self.recent_turns] if self.recent_turns else len(self.messages)
        for index in range(2, end):
            message = self.messages[index]
            if message["role"] != "tool" or index in self._protected:
                continue
            content = message["content"]
            summary = self._summaries.get(index)
            if summary is None:
                refs = _references(content)
                if len(content) <= len(refs) + 100:
                    continue
                handle = await self._save(message["name"], message["tool_call_id"], content)
                summary = f"{len(content)} chars. read_artifact(artifact_id={json.dumps(handle)}) {refs}".rstrip()
            if len(summary) < len(content):
                message["content"] = summary
            self._protected.add(index)
            self._summaries.pop(index, None)

    def snapshot(self) -> dict:
        return {"messages": deepcopy(self.messages), "artifacts": self._local_artifacts.copy(),
                "protected": sorted(self._protected), "summaries": {str(k): v for k, v in self._summaries.items()}}

    def restore(self, state: dict) -> None:
        self.messages = deepcopy(state["messages"])
        self._local_artifacts = state["artifacts"].copy()
        self._protected = set(state["protected"])
        self._summaries = {int(k): v for k, v in state["summaries"].items()}
