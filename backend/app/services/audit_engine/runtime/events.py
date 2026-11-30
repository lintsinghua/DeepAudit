"""Ordered event delivery within one audit task."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field

EventType = Literal[
    "agent_start", "agent_complete", "agent_error", "thinking", "thinking_delta", "reasoning_delta",
    "tool_batch_start", "tool_call", "tool_result", "artifact_submitted", "note_recorded",
    "slice_update", "progress", "warning", "error",
]


class RuntimeEvent(BaseModel):
    task_id: str
    agent_id: str
    agent_role: str
    phase: str
    event_type: EventType
    message: str = ""
    payload: dict = Field(default_factory=dict)
    sequence: int = 0
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TaskEventBus:
    """The sink sees every event. A slow live subscriber can detect gaps by sequence."""

    def __init__(self, task_id: str, *, max_queue_size: int = 256, initial_sequence: int = 0,
                 sink: Callable[[RuntimeEvent], Awaitable[None]] | None = None):
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be positive")
        self.task_id = task_id
        self._capacity = max_queue_size
        self._sink = sink
        self._sequence = initial_sequence
        self._lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[RuntimeEvent]] = set()

    def subscribe(self) -> asyncio.Queue[RuntimeEvent]:
        queue: asyncio.Queue[RuntimeEvent] = asyncio.Queue(self._capacity)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[RuntimeEvent]) -> None:
        self._subscribers.discard(queue)

    async def publish(self, event: RuntimeEvent) -> RuntimeEvent:
        if event.task_id != self.task_id:
            raise ValueError("Event belongs to a different task")
        async with self._lock:
            numbered = event.model_copy(update={"sequence": self._sequence + 1})
            if self._sink is not None:
                await self._sink(numbered)
            self._sequence = numbered.sequence
            for queue in self._subscribers:
                if queue.full():
                    queue.get_nowait()
                    queue.task_done()
                queue.put_nowait(numbered)
            return numbered
