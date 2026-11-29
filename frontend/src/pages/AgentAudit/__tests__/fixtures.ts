import type { AgentFinding, AgentTask, AgentTreeNode } from "@/shared/api/agentTasks";

export function task(overrides: Partial<AgentTask> = {}): AgentTask {
  return {
    id: "task", project_id: "project", name: "项目审计", description: null, task_type: "agent_audit",
    engine_version: "v2", engine_mode: "standard", audit_profile: "standard", max_concurrency: 4,
    status: "completed", current_phase: "reporting", current_step: null,
    repo_stats: null, attack_surface_summary: null, total_files: 5, analyzed_files: 4,
    indexed_files: 5, files_with_findings: 1, total_chunks: 10, slices_total: 4, slices_completed: 3,
    signals_total: 10, signals_triaged: 6, findings_count: 2, verified_count: 1, false_positive_count: 0,
    findings_rejected_fp: 1, total_iterations: 2, tool_calls_count: 3, tokens_used: 120,
    tokens_prompt: 100, tokens_completion: 20, tokens_cached: 25, estimated_cost_usd: null,
    critical_count: 0, high_count: 1, medium_count: 0, low_count: 0, quality_score: 0, security_score: null,
    created_at: "2026-01-01T00:00:00Z", started_at: "2026-01-01T00:01:00Z", completed_at: "2026-01-01T00:02:05Z",
    progress_percentage: 100, audit_scope: null, target_vulnerabilities: null, verification_level: null,
    exclude_patterns: null, target_files: null, error_message: null, ...overrides,
  };
}

export function finding(overrides: Partial<AgentFinding> = {}): AgentFinding {
  return {
    id: "finding", task_id: "task", vulnerability_type: "other", severity: "high", title: "校验缺失",
    description: "用户输入缺少边界检查。", file_path: "src/validation.ts", line_start: 4, line_end: 5,
    code_snippet: null, status: "new", is_verified: false, has_poc: false, poc_code: null, suggestion: null, fix_code: null,
    ai_explanation: null, ai_confidence: null, created_at: "2026-01-01T00:02:00Z",
    cwe_id: null, original_severity: null, evidence_chain: null, hard_gate_passed: null,
    critic_verdict: null, critic_confidence: null, critic_reasoning: null, counter_evidence: null,
    attack_preconditions: null, verification_tier: "unverified", poc_output: null, poc_steps: null,
    slice_id: null, signal_id: null, fix_description: null, ...overrides,
  };
}

type NodeInput = Partial<Omit<AgentTreeNode, "children">> & { agent_id: string; children?: NodeInput[] };

export function treeNodes(nodes: NodeInput[]): AgentTreeNode[] {
  return nodes.map(({ children, ...node }) => ({
    id: node.agent_id, agent_name: "", agent_type: "hunter", parent_agent_id: null, depth: 0,
    task_description: null, knowledge_modules: null, status: "completed", result_summary: null,
    findings_count: 0, iterations: 0, tokens_used: 0, tool_calls: 0, duration_ms: null,
    ...node, children: treeNodes(children ?? []),
  }));
}
