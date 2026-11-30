"""Wait for sibling reservations before declaring a concurrent audit out of tokens."""

import asyncio
from contextlib import aclosing

from ..runtime import BudgetExhaustedError, LLMGateway, TokenBudget
from ..runtime.gateway import TokenTotals


class _PendingSettlement(Exception):
    def __init__(self, event: asyncio.Event):
        self.event = event


class AuditTokenBudget(TokenBudget):
    def __init__(self, cap):
        super().__init__(cap)
        self.in_flight = 0
        self.changed = asyncio.Event()
        self.cost_known = True
        self.has_observed_cost = False

    def snapshot(self, agent_id: str | None = None) -> dict:
        return {
            **super().snapshot(agent_id),
            "cost_known": self.cost_known,
            "has_observed_cost": self.has_observed_cost,
        }

    def restore(self, snapshot: dict, *, allow_cap_increase: bool = False) -> None:
        super().restore(snapshot, allow_cap_increase=allow_cap_increase)
        self.cost_known &= snapshot.get("cost_known", True)
        self.has_observed_cost |= bool(snapshot.get("has_observed_cost")) or any(
            call.settled and call.usage.cost_usd > 0 for call in self._calls.values()
        )

    def account_interrupted_calls(self) -> None:
        # After process loss no live provider request can settle these reservations.
        # Keep their estimated usage billed, as the gateway does on a broken stream.
        for call in self._calls.values():
            if not call.settled:
                call.settled = True
                self.cost_known = False

    def check(self):
        if not self.in_flight:
            super().check()

    def reserve(self, agent_id, prompt, output_limit):
        try:
            reservation = super().reserve(agent_id, prompt, output_limit)
        except BudgetExhaustedError:
            if self.in_flight:
                raise _PendingSettlement(self.changed) from None
            raise
        self.in_flight += 1
        return reservation

    def settle(self, call_id: str, usage: TokenTotals):
        super().settle(call_id, usage)
        reported_cost = "cost_usd" in usage.model_fields_set
        self.cost_known &= reported_cost
        self.has_observed_cost |= reported_cost
        self.in_flight -= 1
        self.changed.set()
        self.changed = asyncio.Event()


class AuditGateway(LLMGateway):
    async def stream(self, *args, **kwargs):
        while True:
            try:
                async with aclosing(super().stream(*args, **kwargs)) as response:
                    async for chunk in response:
                        yield chunk
                return
            except _PendingSettlement as pending:
                # Only a failed reservation is retried. No provider call has started.
                await pending.event.wait()
