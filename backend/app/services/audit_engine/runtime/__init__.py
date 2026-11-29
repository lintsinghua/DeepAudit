"""Public interfaces for a task-scoped audit runtime."""

from .context import ContextManager
from .events import RuntimeEvent, TaskEventBus
from .gateway import BudgetExhaustedError, LLMGateway, ModelRole, TokenBudget
from .loop import AgentConfig, AgentRunner, AgentRunResult
from .tool_protocol import BaseAuditTool, ToolExecutionResult, ToolSpec

__all__ = [
    "AgentConfig", "AgentRunner", "AgentRunResult", "BaseAuditTool", "BudgetExhaustedError",
    "ContextManager", "LLMGateway", "ModelRole", "RuntimeEvent", "TaskEventBus", "TokenBudget",
    "ToolExecutionResult", "ToolSpec",
]
