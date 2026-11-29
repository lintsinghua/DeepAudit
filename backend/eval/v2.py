"""Adapt one label-blind standalone v2 audit to the eval scorecard."""

import asyncio
import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values

from .schema import ActualFinding, RunConfig, Usage


async def run_standalone_audit(
    *,
    project_root: str,
    config: dict,
    verification_level: Literal["static", "sandbox"],
) -> dict:
    options = RunConfig.model_validate(config)
    key = os.environ.get(options.api_key_env) or dotenv_values(".env").get(options.api_key_env)
    if not key:
        raise ValueError(f"Set {options.api_key_env} to run the v2 evaluation")

    from app.services.audit_engine.pipeline import (
        AuditPipelineConfig,
        run_standalone_audit as run_pipeline,
    )
    from app.services.llm import LLMService
    from app.services.llm.factory import LLMFactory

    service = LLMService(
        user_config={
            "llmConfig": {
                "llmProvider": "openrouter",
                "llmModel": options.model,
                "llmBaseUrl": options.base_url,
                "llmApiKey": key,
                "llmReasoningEffort": options.reasoning_effort,
                "llmMaxTokens": 16384,
                "llmTimeout": max(1, round(options.timeout * 1000)),
            }
        }
    )
    adapter = LLMFactory.create_adapter(service.config)
    usage = Usage(cost_usd=0)

    async def meter(state):
        total = state.usage
        usage.tokens_prompt, usage.tokens_completion = total.prompt_tokens, total.completion_tokens
        usage.tokens_cached, usage.tokens_total = total.cached_tokens, total.total_tokens
        usage.cost_usd = total.cost_usd

    try:
        result = await run_pipeline(
            AuditPipelineConfig(
                project_root=Path(project_root),
                use_sandbox=True,
                enable_verifier=True,
                verification_level=verification_level,
                timeout_seconds=options.timeout,
            ),
            service,
            on_state_sync=meter,
        )
        await meter(result)
        if result.status != "completed":
            detail = result.error or (result.warnings[-1] if result.warnings else result.status)
            if result.status == "timed_out":
                raise TimeoutError(detail)
            raise RuntimeError(
                f"Incomplete v2 audit ({result.status}): {detail}".replace(key, "[redacted]")
            )
        findings = [
            ActualFinding.model_validate(
                {**f.model_dump(), "is_verified": f.verification_status == "confirmed"}
            )
            for f in result.findings
        ]
        return {"findings": [f.model_dump() for f in findings], "usage": usage.model_dump()}
    except (Exception, asyncio.CancelledError) as exc:
        # Keep settled charges on the scorecard even when the caller's deadline cancels this case.
        exc.eval_usage = usage
        raise
    finally:
        await adapter.close()
