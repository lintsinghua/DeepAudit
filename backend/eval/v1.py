"""Private, one-case worker for the database-free v1 source-review baseline."""

import asyncio
import json
import os
import sys
from pathlib import Path

from .schema import ActualFinding, RunConfig, Usage


def _save(path: Path, usage: Usage, **result) -> None:
    # The parent can read the last completed call even if it kills a timed-out worker.
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"usage": usage.model_dump(), **result}), encoding="utf-8")
    temporary.replace(path)


async def audit(root: Path, config: RunConfig, usage: Usage, state: Path) -> list[ActualFinding]:
    import litellm
    from litellm.integrations.custom_logger import CustomLogger

    from app.api.v1.endpoints.agent_tasks import _collect_project_info
    from app.services.agent.agents import (
        AnalysisAgent,
        OrchestratorAgent,
        ReconAgent,
        VerificationAgent,
    )
    from app.services.agent.tools import (
        BanditTool,
        CreateVulnerabilityReportTool,
        DataFlowAnalysisTool,
        FileReadTool,
        FileSearchTool,
        ListFilesTool,
        PatternMatchTool,
        QuickAuditTool,
        ReflectTool,
        SandboxManager,
        SmartScanTool,
        ThinkTool,
    )
    from app.services.llm.factory import LLMFactory
    from app.services.llm.service import LLMService

    class Accounting(CustomLogger):
        """Observe the provider response before the v1 adapter drops cost and cache details."""

        async def async_pre_call_deployment_hook(self, kwargs, call_type):
            kwargs["extra_body"] = {
                **(kwargs.get("extra_body") or {}),
                "reasoning": {"effort": config.reasoning_effort},
            }
            _save(state, usage.model_copy(update={"cost_usd": None}))
            return kwargs

        async def async_post_call_success_deployment_hook(self, request_data, response, call_type):
            observed = getattr(response, "usage", None)
            if observed:
                prompt = observed.prompt_tokens or 0
                completion = observed.completion_tokens or 0
                details = getattr(observed, "prompt_tokens_details", None)
                usage.tokens_prompt += prompt
                usage.tokens_completion += completion
                usage.tokens_cached += getattr(details, "cached_tokens", 0) or 0
                usage.tokens_total += observed.total_tokens or prompt + completion
            cost = getattr(observed, "cost", None)
            usage.cost_usd = (
                usage.cost_usd + cost if usage.cost_usd is not None and cost is not None else None
            )
            _save(state, usage)

    class EvalLLMService(LLMService):
        # v1 ends its stream on the finish marker, before OpenAI-compatible endpoints
        # send the final usage-only chunk. Deliver a complete turn through the same agent interface.
        request_error = None

        async def chat_completion_stream(self, messages, temperature=None, max_tokens=None):
            try:
                response = await self.chat_completion_raw(messages, temperature, max_tokens)
            except Exception as error:
                self.request_error = str(error)
                raise
            yield {"type": "done", **response}

    service = EvalLLMService(
        user_config={
            "llmConfig": {
                "llmProvider": "openai",
                "llmBaseUrl": config.base_url,
                "llmModel": config.model,
                "llmApiKey": os.environ[config.api_key_env],
                "llmTimeout": int(config.timeout * 1000),
                "llmFirstTokenTimeout": config.timeout,
            }
        }
    )
    try:
        adapter = LLMFactory.create_adapter(service.config)
    except ValueError as error:
        raise ValueError(
            f"Invalid model or endpoint. Check --model and MODEL_ALLOWED_ENDPOINTS. {error}"
        ) from error

    source = str(root)
    base = {
        tool.name: tool
        for tool in (
            FileReadTool(source),
            FileSearchTool(source),
            ListFilesTool(source),
            ThinkTool(),
            ReflectTool(),
        )
    }
    analysis = {
        tool.name: tool
        for tool in (
            SmartScanTool(source),
            QuickAuditTool(source),
            PatternMatchTool(source),
            DataFlowAnalysisTool(service),
        )
    }
    report_tool = CreateVulnerabilityReportTool(source)
    sandbox = SandboxManager()
    await sandbox.initialize()
    if sandbox.is_available:
        from docker.errors import DockerException

        try:
            await asyncio.to_thread(sandbox._docker_client.images.get, sandbox.config.image)
        except DockerException:
            pass  # The existing image is optional. Never pull/build it as part of an eval.
        else:

            class RepositoryBandit(BanditTool):
                """Run the bundled static scanner over this fixture's read-only mount."""

                async def _execute(self, **kwargs):
                    kwargs["target_path"] = "."
                    return await super()._execute(**kwargs)

            base["bandit_scan"] = RepositoryBandit(source, sandbox)

    verifier = VerificationAgent(service, {**base, report_tool.name: report_tool})
    verifier.config.system_prompt = (
        "Review each candidate using the local source only. Read the cited file, check the data flow "
        "and its guards, and cite the lines supporting or contradicting the finding. Use Thought, "
        "Action and Action Input for the listed tools. Finish with Final Answer and a JSON object "
        "containing findings. For each include title, vulnerability_type, cwe_id, severity, file_path, "
        "line_start, line_end, verdict (confirmed, likely, uncertain or false_positive), and confidence. "
        "Keep the review static. Omit payloads, reproduction scripts and execution requests."
    )
    agents = {
        "recon": ReconAgent(service, base),
        "analysis": AnalysisAgent(service, {**base, **analysis}),
        "verification": verifier,
    }
    orchestrator = OrchestratorAgent(
        service, {"think": base["think"], "reflect": base["reflect"]}, sub_agents=agents
    )
    orchestrator.config.system_prompt += (
        "\nThis evaluation uses static source review. Delegate verification to inspect source and guards only. "
        "All tasks use repository-relative paths and the listed tools. Omit PoCs and execution requests."
    )
    for agent in (orchestrator, *agents.values()):
        agent.set_cancel_callback(lambda: service.request_error is not None)
    project = await _collect_project_info(source, "project")
    project["root"] = "."  # Directory names in labeled fixtures can give away the expected result.
    accounting = Accounting()
    litellm.callbacks.append(accounting)
    try:
        result = await orchestrator.run(
            {
                "project_info": project,
                "project_root": source,
                "config": {"verification_level": "static"},
            }
        )
        if service.request_error or not result.success:
            raise RuntimeError(service.request_error or result.error or "v1 audit failed")
        findings = []
        for raw in result.data["findings"]:
            # Preserve all rows v1 emits to the reports endpoint, including unverified findings.
            fields = {key: value for key, value in raw.items() if value is not None}
            finding = ActualFinding.model_validate(fields)
            finding.is_verified = finding.is_verified or raw.get("verdict") == "confirmed"
            finding.verification_tier = "legacy_verified" if finding.is_verified else "unverified"
            finding.critic_verdict = None
            finding.hard_gate_passed = None
            findings.append(finding)
        return findings
    finally:
        litellm.callbacks.remove(accounting)
        await adapter.close()
        if sandbox.is_available:
            sandbox._docker_client.close()


def _main() -> int:
    root, state = map(Path, sys.argv[1:])
    config = RunConfig.model_validate_json(sys.stdin.buffer.read())
    usage = Usage(cost_usd=0)
    _save(state, usage)
    try:
        findings = asyncio.run(audit(root, config, usage, state))
    except Exception as error:
        message = str(error)
        secret = os.environ.get(config.api_key_env)
        if secret:
            message = message.replace(secret, "[redacted]")
        last_usage = Usage.model_validate(json.loads(state.read_bytes())["usage"])
        _save(state, last_usage, error=message or type(error).__name__)
        return 1
    _save(state, usage, findings=[finding.model_dump() for finding in findings])
    return 0


if __name__ == "__main__":
    sys.exit(_main())
