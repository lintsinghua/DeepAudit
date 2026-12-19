/**
 * Agent Tasks API
 * Agent 审计任务相关的 API 调用
 */

import i18n, { uiLocale } from "@/i18n";
import { downloadBlob } from "@/shared/utils/utils";
import { apiClient, getAccessToken, handleAuthExpired, SessionExpiredError } from "./serverClient";
import { isAxiosError } from "axios";
import { EventSourceParserStream } from "eventsource-parser/stream";

// ============ Types ============

export type EngineMode = "standard" | "deep_joern" | "deep_codeql";
export type AuditProfile = "quick" | "standard" | "deep";
export type VerificationTier = "tier_a_poc" | "tier_b_script" | "tier_c_static" | "legacy_verified" | "unverified";
export type CriticVerdict = "accepted" | "downgraded" | "rejected_fp";

export interface EvidenceStep {
  step: number;
  role: string;
  file_path: string;
  line_start: number;
  line_end: number;
  symbol?: string | null;
  code_snippet?: string;
  explanation?: string;
}

export interface AuditSlice {
  id: string;
  task_id: string;
  slice_key: string;
  slice_type: string;
  title: string;
  priority: string;
  target_files: string[];
  entry_points: string[];
  signal_ids: string[];
  status: string;
  assigned_agent_id: string | null;
  findings_count: number;
  duration_ms: number | null;
}

export interface AuditSastSignal {
  id: string;
  task_id: string;
  tool_name: string;
  rule_id: string;
  cwe_id: string | null;
  severity: string;
  file_path: string;
  line_start: number;
  line_end: number | null;
  message: string;
  snippet: string | null;
  cluster_key: string | null;
  triage_status: string;
  linked_finding_id: string | null;
}

export interface AuditBlackboardNote {
  id: string;
  task_id: string;
  note_type: string;
  note_key: string;
  payload: Record<string, unknown>;
  author_agent_id: string | null;
  created_at: string;
}

export interface AgentTask {
  id: string;
  project_id: string;
  name: string | null;
  description: string | null;
  task_type: string;
  status: string;
  current_phase: string | null;
  current_step: string | null;
  engine_version: "v1" | "v2";
  engine_mode: EngineMode;
  audit_profile: AuditProfile;
  max_concurrency: number;
  token_budget?: number | null;
  timeout_seconds?: number | null;
  repo_stats: Record<string, unknown> | null;
  attack_surface_summary: Record<string, unknown> | null;
  slices_total: number;
  slices_completed: number;
  signals_total: number;
  signals_triaged: number;
  findings_rejected_fp: number;
  tokens_prompt: number;
  tokens_completion: number;
  tokens_cached: number;
  estimated_cost_usd: number | null;

  // 统计
  total_files: number;
  indexed_files: number;
  analyzed_files: number;
  files_with_findings: number;  // 有漏洞发现的文件数
  total_chunks: number;
  findings_count: number;
  verified_count: number;
  false_positive_count: number;

  // Agent 统计
  total_iterations: number;
  tool_calls_count: number;
  tokens_used: number;

  // 严重程度统计
  critical_count: number;
  high_count: number;
  medium_count: number;
  low_count: number;

  // 评分
  quality_score: number;
  security_score: number | null;

  // 时间
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  active_duration_ms?: number | null;
  run_started_at?: string | null;

  // 进度
  progress_percentage: number;

  // 配置
  audit_scope: Record<string, unknown> | null;
  target_vulnerabilities: string[] | null;
  verification_level: string | null;
  exclude_patterns: string[] | null;
  target_files: string[] | null;

  // 错误信息
  error_message: string | null;
}

export interface AgentFinding {
  id: string;
  candidate_id?: string | null;
  task_id: string;
  vulnerability_type: string;
  severity: string;
  title: string;
  description: string | null;

  file_path: string | null;
  line_start: number | null;
  line_end: number | null;
  code_snippet: string | null;

  status: string;
  is_verified: boolean;
  has_poc: boolean;
  poc_code: string | null;

  suggestion: string | null;
  fix_code: string | null;
  ai_explanation: string | null;
  ai_confidence: number | null;
  cwe_id: string | null;
  original_severity: string | null;
  evidence_chain: EvidenceStep[] | null;
  hard_gate_passed: boolean | null;
  critic_verdict: CriticVerdict | null;
  critic_confidence: number | null;
  critic_reasoning: string | null;
  counter_evidence: Record<string, unknown>[] | null;
  attack_preconditions: string | null;
  verification_tier: VerificationTier;
  poc_output: string | null;
  poc_steps: string[] | null;
  slice_id: string | null;
  signal_id: string | null;
  fix_description: string | null;

  created_at: string;
}

export interface AgentEvent {
  id: string;
  task_id: string;
  event_type: string;
  type?: string;
  agent_id?: string | null;
  agent_role?: string | null;
  agent_name?: string;
  payload?: Record<string, unknown> | null;
  tool?: { name?: string; input?: unknown; output?: unknown; duration_ms?: number };
  token?: string;
  accumulated?: string;
  status?: string;
  phase: string | null;
  message: string | null;
  tool_name: string | null;
  tool_input?: unknown;
  tool_output?: unknown;
  tool_duration_ms: number | null;
  finding_id: string | null;
  severity?: string | null;
  verdict?: string | null;
  verification_tier?: string | null;
  verification_status?: string | null;
  tokens_used?: number;
  metadata?: Record<string, unknown> | null;
  sequence: number;
  timestamp: string;
}

export interface CreateAgentTaskRequest {
  project_id: string;
  engine_mode?: EngineMode;
  audit_profile?: AuditProfile;
  max_concurrency?: number;
  name?: string;
  description?: string;
  audit_scope?: Record<string, unknown>;
  target_vulnerabilities?: string[];
  verification_level?: "analysis_only" | "sandbox" | "generate_poc";
  branch_name?: string;
  exclude_patterns?: string[];
  target_files?: string[];
  max_iterations?: number;
  token_budget?: number;
  timeout_seconds?: number;
}

export interface AgentTaskSummary {
  task_id: string;
  status: string;
  progress_percentage: number;
  security_score: number;
  quality_score: number;
  statistics: {
    total_files: number;
    indexed_files: number;
    analyzed_files: number;
    files_with_findings: number;
    total_chunks: number;
    findings_count: number;
    verified_count: number;
    false_positive_count: number;
  };
  severity_distribution: {
    critical: number;
    high: number;
    medium: number;
    low: number;
  };
  vulnerability_types: Record<string, { total: number; verified: number }>;
  duration_seconds: number | null;
}

// ============ API Functions ============

/**
 * 创建 Agent 审计任务
 */
export async function createAgentTask(data: CreateAgentTaskRequest): Promise<AgentTask> {
  const response = await apiClient.post("/agent-tasks/", data);
  return response.data;
}

/**
 * 获取 Agent 任务列表
 */
export async function getAgentTasks(params?: {
  project_id?: string;
  status?: string;
  skip?: number;
  limit?: number;
}): Promise<AgentTask[]> {
  const response = await apiClient.get("/agent-tasks/", { params });
  return response.data;
}

/**
 * 获取 Agent 任务详情
 */
export async function getAgentTask(taskId: string): Promise<AgentTask> {
  const response = await apiClient.get(`/agent-tasks/${taskId}`);
  return response.data;
}

/**
 * 启动 Agent 任务
 */
export async function startAgentTask(taskId: string): Promise<{ message: string; task_id: string }> {
  const response = await apiClient.post(`/agent-tasks/${taskId}/start`);
  return response.data;
}

export async function resumeAgentTask(taskId: string, body?: {
  checkpoint_id?: string; token_budget?: number; additional_token_budget?: number; timeout_seconds?: number;
}): Promise<{ message: string; task_id: string; token_budget?: number | null }> {
  const response = await apiClient.post(`/agent-tasks/${taskId}/resume`, body);
  return response.data;
}

/**
 * 取消 Agent 任务
 */
export async function cancelAgentTask(taskId: string): Promise<{ message: string; task_id: string }> {
  const response = await apiClient.post(`/agent-tasks/${taskId}/cancel`);
  return response.data;
}

/**
 * 获取 Agent 任务事件列表
 */
export async function listAgentEvents(
  taskId: string,
  params?: { after_sequence?: number; before_sequence?: number; limit?: number },
  signal?: AbortSignal,
): Promise<AgentEvent[]> {
  const response = await apiClient.get<AgentEvent[]>(`/agent-tasks/${taskId}/events/list`, {
    params, signal,
    // The live journal holds its oldest page in place for the duration of a backward read.
    ...(params?.before_sequence && !params.after_sequence && { timeout: 30_000 }),
  });
  return response.data;
}

export async function exportAgentEvents(
  taskId: string, format: "json" | "markdown", agentId?: string,
): Promise<Blob> {
  const response = await apiClient.get<Blob>(`/agent-tasks/${taskId}/events/export`, {
    params: { format, agent_id: agentId },
    responseType: "blob",
  });
  return response.data;
}

export const getAgentEvents = listAgentEvents;

/**
 * 获取 Agent 任务发现列表
 */
export async function getAgentFindings(
  taskId: string,
  params?: {
    severity?: string;
    vulnerability_type?: string;
    is_verified?: boolean;
    include_rejected?: boolean;
    verification_tier?: string;
    critic_verdict?: string;
    skip?: number;
    limit?: number;
  }
): Promise<AgentFinding[]> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/findings`, { params });
  return response.data;
}

export async function getAgentSlices(taskId: string): Promise<AuditSlice[]> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/slices`);
  return response.data;
}

export async function getAgentSignals(taskId: string, params?: {
  tool_name?: string;
  triage_status?: string;
  severity?: string;
  skip?: number;
  limit?: number;
}): Promise<AuditSastSignal[]> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/signals`, { params });
  return response.data;
}

export async function getAgentBlackboard(taskId: string, noteType?: string): Promise<AuditBlackboardNote[]> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/blackboard`, {
    params: noteType ? { note_type: noteType } : undefined,
  });
  return response.data;
}

/**
 * 获取单个发现详情
 */
export async function getAgentFinding(taskId: string, findingId: string): Promise<AgentFinding> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/findings/${findingId}`);
  return response.data;
}

/**
 * 更新发现状态
 */
export async function updateAgentFinding(
  taskId: string,
  findingId: string,
  data: { status?: string }
): Promise<AgentFinding | { finding_id: string; status: string; message?: string }> {
  const url = `/agent-tasks/${taskId}/findings/${findingId}`;
  try {
    return (await apiClient.patch(url, data)).data;
  } catch (error) {
    // The legacy PATCH handler names human confirmation "verified".
    if (data.status !== "confirmed" || !isAxiosError(error) || error.response?.status !== 400 ||
        error.response.data?.detail !== i18n.t("common:invalidStatusConfirmed")) throw error;
    return (await apiClient.patch(url, { status: "verified" })).data;
  }
}

/**
 * 获取任务摘要
 */
export async function getAgentTaskSummary(taskId: string): Promise<AgentTaskSummary> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/summary`);
  return response.data;
}

export const SSE_IDLE_TIMEOUT_MS = 45_000;

function eventStreamUrl(taskId: string, afterSequence: number) {
  return apiClient.getUri({ url: `/agent-tasks/${taskId}/events`, params: { after_sequence: afterSequence } });
}

/**
 * 使用 fetch 流式获取事件（支持自定义 headers）
 */
export async function* streamAgentEvents(
  taskId: string,
  afterSequence = 0,
  signal?: AbortSignal,
  onOpen?: () => void,
): AsyncGenerator<Partial<AgentEvent>, void, unknown> {
  const controller = new AbortController();
  let idleTimer: ReturnType<typeof setTimeout> | undefined;
  const resetIdleTimer = () => {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      controller.abort(new DOMException(i18n.t("common:requestTimeout"), "TimeoutError"));
    }, SSE_IDLE_TIMEOUT_MS);
  };
  const abort = () => controller.abort(signal?.reason);
  if (signal?.aborted) abort();
  signal?.addEventListener("abort", abort, { once: true });
  resetIdleTimer();
  try {
    const token = getAccessToken();
    const response = await fetch(eventStreamUrl(taskId, afterSequence), {
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        Accept: "text/event-stream",
      },
      signal: controller.signal,
    });
    if (response.status === 401) {
      handleAuthExpired(token);
      throw new SessionExpiredError(i18n.t("common:yourSessionIsMissingOrHasExpiredSignIn"));
    }
    if (!response.ok) throw new Error(i18n.t("agent:eventStreamError", { status: response.statusText }));
    if (!response.body) throw new Error(i18n.t("common:uiNoResponseBody"));

    const reader = response.body.pipeThrough(new TextDecoderStream(), { signal: controller.signal })
      .pipeThrough(new EventSourceParserStream({ onComment: resetIdleTimer })).getReader();
    try {
      resetIdleTimer();
      onOpen?.();
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        resetIdleTimer();
        try {
          const frame = JSON.parse(value.data);
          if (frame && typeof frame === "object" && !Array.isArray(frame)) {
            yield { ...frame, event_type: frame.event_type || frame.type || value.event, id: frame.id || value.id };
          }
        } catch {
          // Non-JSON keepalives from older deployments.
        }
      }
    } finally {
      await reader.cancel().catch(() => undefined);
      reader.releaseLock();
    }
  } finally {
    clearTimeout(idleTimer);
    signal?.removeEventListener("abort", abort);
    controller.abort();
  }
}

// ============ Agent Tree Types ============

export interface AgentTreeNode {
  id: string;
  agent_id: string;
  agent_name: string;
  agent_type: string;
  role?: string | null;
  slice_id?: string | null;
  parent_agent_id: string | null;
  depth: number;
  task_description: string | null;
  knowledge_modules: string[] | null;
  status: "created" | "running" | "completed" | "failed" | "waiting" | "superseded";
  result_summary: string | null;
  findings_count: number;
  iterations: number;
  tokens_used: number;
  tool_calls: number;
  duration_ms: number | null;
  children: AgentTreeNode[];
}

export interface AgentTreeResponse {
  task_id: string;
  root_agent_id: string | null;
  total_agents: number;
  running_agents: number;
  completed_agents: number;
  failed_agents: number;
  total_findings: number;
  nodes: AgentTreeNode[];
}

export interface AgentCheckpoint {
  id: string;
  agent_id: string;
  agent_name: string;
  agent_type: string;
  iteration: number;
  status: string;
  total_tokens: number;
  tool_calls: number;
  findings_count: number;
  checkpoint_type: "auto" | "manual" | "error" | "final";
  checkpoint_name: string | null;
  created_at: string | null;
}

export interface CheckpointDetail extends AgentCheckpoint {
  task_id: string;
  parent_agent_id: string | null;
  state_data: Record<string, unknown>;
  metadata: Record<string, unknown> | null;
}

// ============ Agent Tree API Functions ============

/**
 * 获取任务的 Agent 树结构
 */
export async function getAgentTree(taskId: string, legacy = false): Promise<AgentTreeResponse> {
  try {
    return (await apiClient.get(`/agent-tasks/${taskId}/tree`)).data;
  } catch (error) {
    if (!legacy || !isAxiosError(error) || error.response?.status !== 404) throw error;
    return (await apiClient.get(`/agent-tasks/${taskId}/agent-tree`)).data;
  }
}

/**
 * 获取任务的检查点列表
 */
export async function getAgentCheckpoints(
  taskId: string,
  params?: { agent_id?: string; limit?: number }
): Promise<AgentCheckpoint[]> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/checkpoints`, { params });
  return response.data;
}

/**
 * 获取检查点详情
 */
export async function getCheckpointDetail(
  taskId: string,
  checkpointId: string
): Promise<CheckpointDetail> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/checkpoints/${checkpointId}`);
  return response.data;
}


/**
 * 下载 Agent 任务报告
 */
export async function downloadAgentReport(taskId: string, format: "markdown" | "json" = "markdown"): Promise<void> {
  const response = await apiClient.get(`/agent-tasks/${taskId}/report`, {
    params: { format, locale: uiLocale() },
    responseType: 'blob',
  });

  // Calculate filename
  let filename = `audit-report-${taskId.slice(0, 8)}.md`;
  if (format === 'json') {
    filename = `audit-report-${taskId.slice(0, 8)}.json`;
  }

  // Try to get filename from header
  const contentDisposition = response.headers['content-disposition'];
  if (contentDisposition) {
    const match = contentDisposition.match(/filename=(.+)/);
    if (match && match[1]) filename = match[1].replace(/['"]/g, ''); // Remove quotes if present
  }

  downloadBlob(new Blob([response.data]), filename);
}

