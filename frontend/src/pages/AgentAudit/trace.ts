import i18n from "@/i18n";
import type { AgentEvent } from "@/shared/api/agentTasks";
import { truncateOutput } from "./utils";

export type TraceEvent = Partial<AgentEvent>;
export interface TraceCall {
  id?: string;
  order?: number;
  name: string;
  status: "running" | "completed" | "failed";
  started?: string;
  duration?: number;
  input: string;
  output: string;
}

interface TraceEntry {
  key: string;
  agent: string;
  timestamp?: string;
  eventType: string;
  order?: number;
}
type Channel = "reasoning" | "thinking";
export type TraceRow = TraceEntry & (
  | { kind: "reasoning"; text: string; streaming?: boolean; channel?: Channel }
  | { kind: "tools"; calls: TraceCall[]; count?: number }
  | { kind: "event"; text: string; detail: string; severity?: string; findingId?: string;
      verdict?: string; verificationTier?: string; verificationStatus?: string; artifactType?: string; reasoning?: string }
);

export interface TraceState {
  rows: TraceRow[];
  sequence: number;
  // Local arrival order also works for unnumbered v1 events and interleaved tool batches.
  order?: number;
  // Indices are stable because trace rows are append-only.
  reasoning: Map<string, number>;
  batches: Map<string, number>;
  pending: Map<string, number[]>;
}

export function emptyTrace(): TraceState {
  return { rows: [], sequence: 0, reasoning: new Map(), batches: new Map(), pending: new Map() };
}

const stringValue = (...values: unknown[]): string =>
  values.find((value): value is string => typeof value === "string" && value.length > 0) ?? "";

function preview(value: unknown) {
  if (value == null) return "";
  return truncateOutput(typeof value === "string" ? value : JSON.stringify(value, null, 2), 800);
}

const reasoningEvents = new Set(["reasoning_delta", "thinking_delta", "thinking_start", "thinking_token", "thinking_end"]);
const legacyThoughts = new Set(["llm_thought", "llm_decision", "llm_start", "llm_complete", "llm_action", "llm_observation"]);
const toolEvents = new Set(["tool_batch_start", "tool_call", "tool_call_start", "tool_result", "tool_call_end", "tool_call_error", "tool_error"]);
export const traceLabels: Record<string, string> = {
  get slice_update() { return i18n.t("agent:sliceUpdated"); },
  get note_recorded() { return i18n.t("agent:blackboardEntryRecorded"); },
  get finding() { return i18n.t("agent:newFinding"); },
  get finding_new() { return i18n.t("agent:newFinding"); },
  get finding_verified() { return i18n.t("agent:findingVerified"); },
  get finding_rejected_fp() { return i18n.t("agent:criticRejectedFalsePositives"); },
  get finding_false_positive() { return i18n.t("agent:markedAsFalsePositive"); },
  get agent_start() { return i18n.t("agent:agentStarted"); },
  get agent_complete() { return i18n.t("agent:agentCompleted"); },
  get task_start() { return i18n.t("agent:taskStarted"); },
  get task_complete() { return i18n.t("agent:taskCompleted"); },
  get task_error() { return i18n.t("common:taskFailed"); },
  get task_end() { return i18n.t("agent:taskEnded"); },
  get task_cancel() { return i18n.t("common:taskCancelled"); },
  get phase_start() { return i18n.t("agent:phaseStarted"); },
  get phase_complete() { return i18n.t("agent:phaseCompleted"); },
  get finding_update() { return i18n.t("agent:criticReviewUpdated"); },
  get artifact_submitted() { return i18n.t("agent:auditArtifactSubmitted"); },
  get architecture_plan() { return i18n.t("agent:architecturePlan"); },
  get slice_complete() { return i18n.t("agent:sliceCompleted"); },
  get warning() { return i18n.t("common:warning"); },
  get error() { return i18n.t("common:error"); },
  get agent_error() { return i18n.t("agent:agentFailed"); },
};

function addToolEvent(state: TraceState, base: TraceEntry, event: TraceEvent) {
  const { rows, batches, pending } = state;
  const { agent, eventType } = base;
  const data = { ...event.metadata, ...event.payload };
  const callId = stringValue(data.call_id, data.tool_call_id);
  const name = stringValue(event.tool_name, event.tool?.name, data.tool_name, data.name, event.message) || i18n.t("agent:tools");
  const batchId = stringValue(data.batch_id);
  const batchKey = JSON.stringify([agent, batchId]);
  // v1 supplies only the tool name. v2 call IDs distinguish same-name concurrent calls.
  const callKey = JSON.stringify([agent, callId || name]);
  if (eventType === "tool_batch_start") {
    batches.set(batchKey, rows.length);
    batches.set(agent, rows.length);
    rows.push({ ...base, kind: "tools", calls: [], count: typeof data.count === "number" ? data.count : undefined });
    return;
  }
  const starting = eventType === "tool_call" || eventType === "tool_call_start";
  const pendingRows = pending.get(callKey) ?? [];
  let index = starting ? undefined : pendingRows[0];
  index ??= batches.get(batchId ? batchKey : agent);
  if (index === undefined) {
    index = rows.length;
    rows.push({ ...base, kind: "tools", calls: [] });
  }
  const batch = rows[index];
  if (batch.kind !== "tools") return;
  const calls = [...batch.calls];
  const position = starting ? -1 : calls.findIndex(call =>
    call.status === "running" && (callId ? call.id === callId : call.name === name));
  const previous = calls[position];
  const duration = event.tool_duration_ms ?? event.tool?.duration_ms ?? data.duration_ms;
  const elapsed = previous?.started && event.timestamp ? Date.parse(event.timestamp) - Date.parse(previous.started) : NaN;
  const call: TraceCall = {
    id: callId || undefined,
    order: previous?.order ?? base.order,
    name: previous?.name ?? name,
    status: starting ? "running" : eventType.includes("error") || data.is_error === true ? "failed" : "completed",
    started: previous?.started ?? event.timestamp,
    duration: typeof duration === "number" ? duration : elapsed >= 0 ? elapsed : undefined,
    input: previous?.input || preview(event.tool_input ?? event.tool?.input ?? data.input ?? data.arguments ?? data.input_preview),
    output: preview(event.tool_output ?? event.tool?.output ?? data.output ?? data.result ?? data.output_preview ?? data.preview),
  };
  if (position >= 0) calls[position] = call;
  else calls.push(call);
  rows[index] = { ...batch, calls };
  if (starting) pending.set(callKey, [...pendingRows, index]);
  else if (pendingRows.length > 1) pending.set(callKey, pendingRows.slice(1));
  else pending.delete(callKey);
  if (batch.count && calls.length >= batch.count && calls.every(item => item.status !== "running")) {
    if (batches.get(agent) === index) batches.delete(agent);
    if (batches.get(batchKey) === index) batches.delete(batchKey);
  }
}

function closeStream(state: TraceState, key: string) {
  const index = state.reasoning.get(key);
  if (index === undefined) return;
  const row = state.rows[index];
  if (row.kind === "reasoning") state.rows[index] = { ...row, streaming: false };
  state.reasoning.delete(key);
}

/** History pages and live frames take the same path. The API orders persisted events by sequence. */
export function reduceTrace(previous: TraceState, events: readonly TraceEvent[]): TraceState {
  const state = {
    rows: [...previous.rows], sequence: previous.sequence, order: previous.order ?? previous.rows.length, reasoning: new Map(previous.reasoning),
    batches: new Map(previous.batches), pending: new Map(previous.pending),
  };
  for (const event of events) {
    const eventType = event.event_type || event.type;
    if (!eventType) continue;
    if (event.sequence && event.sequence <= state.sequence) continue;
    if (event.sequence) state.sequence = event.sequence;
    if (eventType === "heartbeat" || eventType === "timeout") continue;
    const data = { ...event.metadata, ...event.payload };
    const agent = stringValue(event.agent_id, data.agent_id, event.agent_name, data.agent_name, data.agent);
    const base = {
      key: event.id || (event.sequence ? `seq-${event.sequence}` : `row-${state.rows.length}`),
      agent, timestamp: event.timestamp, eventType, order: state.order++,
    };
    if (reasoningEvents.has(eventType) || eventType === "thinking") {
      const channel = eventType === "reasoning_delta" || (eventType === "thinking" && data.channel === "reasoning") ? "reasoning" : "thinking";
      const channelKey = JSON.stringify([agent, channel]);
      if (eventType === "thinking_start") closeStream(state, channelKey);
      const index = state.reasoning.get(channelKey);
      const oldRow = index === undefined ? undefined : state.rows[index];
      const streaming = eventType !== "thinking" && eventType !== "thinking_end";
      const accumulated = eventType === "thinking"
        ? stringValue(data.content, event.message, data.thought, event.accumulated)
        : stringValue(event.accumulated, data.accumulated);
      const delta = stringValue(event.token, data.delta, data.token, data.content, event.message);
      const text = accumulated || (oldRow?.kind === "reasoning" ? oldRow.text : "") + delta;
      if (oldRow?.kind === "reasoning" && index !== undefined) {
        state.rows[index] = { ...oldRow, text, streaming, channel };
      } else {
        if (streaming) state.reasoning.set(channelKey, state.rows.length);
        state.rows.push({ ...base, kind: "reasoning", text, streaming, channel });
      }
      if (!streaming) state.reasoning.delete(channelKey);
      continue;
    }
    closeStream(state, JSON.stringify([agent, "reasoning"]));
    closeStream(state, JSON.stringify([agent, "thinking"]));
    if (toolEvents.has(eventType)) {
      addToolEvent(state, base, event);
    } else if (legacyThoughts.has(eventType)) {
      state.rows.push({ ...base, kind: "reasoning", text: stringValue(event.message, data.thought), streaming: false });
    } else {
      const artifact: Record<string, unknown> = data.artifact && typeof data.artifact === "object" && !Array.isArray(data.artifact)
        ? data.artifact as Record<string, unknown> : {};
      state.rows.push({
        ...base, kind: "event", text: stringValue(event.message, data.title, artifact.title, data.status, event.status),
        detail: preview(Object.keys(data).length ? data : event.finding_id),
        reasoning: stringValue(data.reasoning, data.critic_reasoning, artifact.reasoning, artifact.critic_reasoning) || undefined,
        severity: stringValue(event.severity, data.severity, artifact.severity, artifact.calibrated_severity) || undefined,
        findingId: stringValue(data.finding_id, artifact.finding_id, event.finding_id) || undefined,
        verdict: stringValue(event.verdict, data.verdict, artifact.verdict, data.critic_verdict, artifact.critic_verdict) || undefined,
        verificationTier: stringValue(event.verification_tier, data.verification_tier, artifact.verification_tier) || undefined,
        verificationStatus: stringValue(event.verification_status, data.verification_status, artifact.verification_status) || undefined,
        artifactType: stringValue(data.artifact_type, artifact.artifact_type) || undefined,
      });
    }
  }
  return state;
}
