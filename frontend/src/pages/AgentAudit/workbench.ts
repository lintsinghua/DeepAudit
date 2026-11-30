import type { AgentFinding, AgentTask, CriticVerdict, EvidenceStep, VerificationTier } from "@/shared/api/agentTasks";

export const phases = [
  ["baseline", "Baseline"], ["architect", "Architect"], ["hunting", "Parallel Hunt"],
  ["critic", "Critic"], ["verification", "Verify"], ["reporting", "Report"],
] as const;

export function isV2Task(task: { engine_version?: AgentTask["engine_version"] | null }) {
  return task.engine_version === "v2";
}

export function percent(numerator: number, denominator: number): number | null {
  return denominator > 0 ? Math.min(100, Math.max(0, Math.round(100 * numerator / denominator))) : null;
}

export function auditTokens(task: AgentTask) {
  return (isV2Task(task) && task.tokens_prompt + task.tokens_completion) || task.tokens_used || 0;
}

export function locationLabel(path: string | null, start?: number | null, end?: number | null) {
  if (!path) return "";
  if (!start) return path;
  return end && end > start ? `${path}:${start}-${end}` : `${path}:${start}`;
}

export function orderedEvidence(steps: EvidenceStep[] | null | undefined) {
  return [...(steps ?? [])].sort((a, b) => a.step - b.step);
}

export const severityLabels: Record<string, string> = {
  critical: "严重", high: "高危", medium: "中危", low: "低危", info: "提示",
};

export const statusLabels: Record<string, string> = {
  created: "已创建", pending: "待处理", initializing: "初始化中", running: "执行中", waiting: "等待中",
  indexing: "索引中", planning: "规划中", analyzing: "分析中", verifying: "验证中", reporting: "生成报告",
  completed: "已完成", failed: "失败", cancelled: "已取消", paused: "已暂停", skipped_budget: "预算不足，已跳过",
  superseded: "已重跑",
  confirmed: "已确认", false_positive: "误报", duplicate: "重复", skipped: "已跳过", new: "新发现",
  fixed: "已修复", verified: "已验证", needs_review: "待复核", wont_fix: "暂不修复",
};

const tiers: Record<VerificationTier, string> = {
  tier_a_poc: "Tier A / PoC 已复现", tier_b_script: "Tier B / 脚本实测",
  tier_c_static: "Tier C / 静态证据链确证", legacy_verified: "Legacy v1", unverified: "待验证",
};

export function tierLabel(tier: VerificationTier | undefined, legacy = false) {
  return legacy ? tiers.legacy_verified : tiers[tier ?? "unverified"] ?? tiers.unverified;
}

const verdicts: Record<CriticVerdict, string> = {
  accepted: "采纳", downgraded: "降级采纳", rejected_fp: "拦截误报",
};

export function verdictLabel(verdict: CriticVerdict | null) {
  return verdict ? verdicts[verdict] : "待审查";
}

export type FindingGroup = "confirmed" | "review" | "rejected";
export function findingGroup(finding: Pick<AgentFinding, "critic_verdict" | "verification_tier" | "is_verified">, legacy: boolean): FindingGroup {
  if (legacy) return finding.is_verified || finding.verification_tier === "legacy_verified" ? "confirmed" : "review";
  if (finding.critic_verdict === "rejected_fp") return "rejected";
  const verified = ["tier_a_poc", "tier_b_script", "tier_c_static"].includes(finding.verification_tier);
  return verified && (finding.critic_verdict === "accepted" || finding.critic_verdict === "downgraded") ? "confirmed" : "review";
}

export const groupLabels: Record<FindingGroup, string> = {
  confirmed: "已确证高置信", review: "待复核", rejected: "Critic 已拦截误报 (FP)",
};

export function elapsedTime(task: Pick<AgentTask, "status" | "started_at" | "completed_at" | "active_duration_ms" | "run_started_at">, now: number) {
  let duration: number;
  const anchor = task.run_started_at ? Date.parse(task.run_started_at) : NaN;
  if (task.active_duration_ms != null && ["completed", "cancelled", "failed", "paused"].includes(task.status)) {
    duration = task.active_duration_ms;
  } else if (task.active_duration_ms != null && task.status === "running" && Number.isFinite(anchor)) {
    duration = task.active_duration_ms + Math.max(0, now - anchor);
  } else {
    if (!task.started_at) return "—";
    const end = task.completed_at ? Date.parse(task.completed_at) : now;
    if (!task.completed_at && ["completed", "cancelled", "failed"].includes(task.status)) return "—";
    duration = end - Date.parse(task.started_at);
  }
  const seconds = Math.floor(duration / 1000);
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  return hours ? `${hours}h ${minutes}m` : minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
}
