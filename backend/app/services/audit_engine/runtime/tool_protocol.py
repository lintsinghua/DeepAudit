"""Typed function declarations and model-readable execution results."""

import asyncio
import json
from abc import ABC, abstractmethod
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

try:
    from json_repair import repair_json
except ImportError:  # pragma: no cover
    repair_json = None

Args = TypeVar("Args", bound=BaseModel)


class ToolExecutionResult(BaseModel):
    content: str
    is_error: bool = False
    artifact: dict | None = None
    note: str | dict | None = None
    terminal: bool = False
    outcome_unknown: bool = False

    @classmethod
    def failure(cls, code: str, message: str, **details) -> "ToolExecutionResult":
        return cls(content=json.dumps({"error": code, "message": message, **details}, ensure_ascii=False),
                   is_error=True)


def _clean_schema(schema: dict) -> None:
    # Property/definition names (including a property named "title") are user data.
    schema.pop("title", None)
    if "const" in schema:
        schema["enum"] = [schema.pop("const")]
    if isinstance(schema.get("anyOf"), list):
        non_null = [
            child
            for child in schema["anyOf"]
            if not (isinstance(child, dict) and child.get("type") == "null" and len(child) == 1)
        ]
        if len(non_null) == 1 and len(non_null) < len(schema["anyOf"]) and isinstance(non_null[0], dict):
            target = dict(non_null[0])
            schema.pop("anyOf")
            if schema.get("default") is None:
                schema.pop("default", None)
            for k, v in target.items():
                schema.setdefault(k, v)
    for key in ("properties", "$defs", "patternProperties"):
        for child in schema.get(key, {}).values():
            if isinstance(child, dict):
                _clean_schema(child)
    for key in ("items", "additionalProperties", "not"):
        if isinstance(schema.get(key), dict):
            _clean_schema(schema[key])
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        for child in schema.get(key, []):
            if isinstance(child, dict):
                _clean_schema(child)
    if not schema.get("$defs"):
        schema.pop("$defs", None)


class ToolSpec(Generic[Args]):
    name: str
    description: str
    args_model: type[Args]
    read_only: bool = True
    timeout_seconds: float = 60.0

    def set_timeout(self, seconds: float) -> None:
        # A specialized tool may have a tighter ceiling than the task default.
        ceiling = type(self).timeout_seconds
        self.timeout_seconds = seconds if ceiling == ToolSpec.timeout_seconds else min(seconds, ceiling)

    def to_openai_schema(self) -> dict:
        parameters = self.args_model.model_json_schema()
        _clean_schema(parameters)
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": parameters,
        }}


class BaseAuditTool(ToolSpec[Args], ABC):
    @abstractmethod
    async def execute(self, args: Args) -> ToolExecutionResult:
        """Execute a validated call using this task's injected dependencies."""

    async def run(self, raw_args: dict | str) -> ToolExecutionResult:
        try:
            if isinstance(raw_args, str):
                args = self.args_model.model_validate_json(raw_args)
            else:
                args = self.args_model.model_validate(raw_args)
        except ValidationError as exc:
            repaired_args = None
            if (
                isinstance(raw_args, str)
                and repair_json is not None
                and any(issue.get("type") == "json_invalid" for issue in exc.errors())
            ):
                try:
                    repaired = repair_json(raw_args)
                    repaired_args = self.args_model.model_validate_json(repaired)
                except Exception:
                    repaired_args = None
            if repaired_args is not None:
                args = repaired_args
            else:
                issues = [{"field": ".".join(map(str, issue["loc"])), "message": issue["msg"]}
                          for issue in exc.errors(include_url=False, include_input=False)]
                return ToolExecutionResult.failure(
                    "invalid_arguments",
                    "Correct the arguments according to issues and do not repeat the same invalid call.",
                    tool=self.name,
                    issues=issues,
                )
        try:
            async with asyncio.timeout(self.timeout_seconds):
                return await self.execute(args)
        except TimeoutError:
            result = ToolExecutionResult.failure("timeout", f"{self.name} exceeded its time limit.")
        except Exception as exc:
            result = ToolExecutionResult.failure("tool_error", str(exc), tool=self.name)
        result.outcome_unknown = True
        return result
