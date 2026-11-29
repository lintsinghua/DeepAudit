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
        self.cost_known &= "cost_usd" in usage.model_fields_set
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
