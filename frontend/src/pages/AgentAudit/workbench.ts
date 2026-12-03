import i18n from "@/i18n";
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
  get critical() { return i18n.t("common:critical"); },
  get high() { return i18n.t("agent:high"); },
  get medium() { return i18n.t("agent:medium"); },
  get low() { return i18n.t("agent:low"); },
  get info() { return i18n.t("agent:severityInfo"); },
};

export const statusLabels: Record<string, string> = {
  get created() { return i18n.t("agent:created"); },
  get pending() { return i18n.t("common:pending"); },
  get initializing() { return i18n.t("agent:initializing"); },
  get running() { return i18n.t("agent:running"); },
  get waiting() { return i18n.t("common:waiting"); },
  get indexing() { return i18n.t("agent:indexing"); },
  get planning() { return i18n.t("agent:planning"); },
  get analyzing() { return i18n.t("common:analyzing"); },
  get verifying() { return i18n.t("agent:verifying"); },
  get reporting() { return i18n.t("agent:generatingReport"); },
  get completed() { return i18n.t("common:completed"); },
  get failed() { return i18n.t("common:failed"); },
  get cancelled() { return i18n.t("common:cancelled"); },
  get paused() { return i18n.t("common:paused"); },
  get skipped_budget() { return i18n.t("agent:skippedDueToBudget"); },
  get superseded() { return i18n.t("agent:rerun"); },
  get confirmed() { return i18n.t("agent:confirmedStatus"); },
  get false_positive() { return i18n.t("common:falsePositive"); },
  get duplicate() { return i18n.t("common:duplicate"); },
  get skipped() { return i18n.t("agent:skipped"); },
  get new() { return i18n.t("agent:newFinding"); },
  get open() { return i18n.t("common:pending"); },
  get fixed() { return i18n.t("common:fixed"); },
  get verified() { return i18n.t("common:verified"); },
  get needs_review() { return i18n.t("agent:suspiciousNeedsReview"); },
  get wont_fix() { return i18n.t("agent:wontFix"); },
};

const tiers: Record<VerificationTier, string> = {
  get tier_a_poc() { return i18n.t("agent:tierAPocReproduced"); },
  get tier_b_script() { return i18n.t("agent:tierBScriptVerified"); },
  get tier_c_static() { return i18n.t("agent:tierCStaticEvidenceChainConfirmed"); }, legacy_verified: "Legacy v1", get unverified() { return i18n.t("agent:awaitingVerification"); },
};

export function tierLabel(tier: VerificationTier | undefined, legacy = false) {
  return legacy ? tiers.legacy_verified : tiers[tier ?? "unverified"] ?? tiers.unverified;
}

const verdicts: Record<CriticVerdict, string> = {
  get accepted() { return i18n.t("agent:accepted"); },
  get downgraded() { return i18n.t("agent:acceptedAtLowerSeverity"); },
  get rejected_fp() { return i18n.t("agent:falsePositiveRejected"); },
};

export function verdictLabel(verdict: CriticVerdict | null) {
  return verdict ? verdicts[verdict] : i18n.t("agent:awaitingReview");
}

export type FindingGroup = "confirmed" | "review" | "rejected";
export function findingGroup(finding: Pick<AgentFinding, "critic_verdict" | "verification_tier" | "is_verified">, legacy: boolean): FindingGroup {
  if (legacy) return finding.is_verified || finding.verification_tier === "legacy_verified" ? "confirmed" : "review";
  if (finding.critic_verdict === "rejected_fp") return "rejected";
  const verified = ["tier_a_poc", "tier_b_script", "tier_c_static"].includes(finding.verification_tier);
  return verified && (finding.critic_verdict === "accepted" || finding.critic_verdict === "downgraded") ? "confirmed" : "review";
}

export const groupLabels: Record<FindingGroup, string> = {
  get confirmed() { return i18n.t("agent:highConfidenceFindings"); },
  get review() { return i18n.t("agent:needsReview"); },
  get rejected() { return i18n.t("agent:falsePositivesRejectedByCritic"); },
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
