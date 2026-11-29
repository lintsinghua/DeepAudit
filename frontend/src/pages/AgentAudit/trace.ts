import type { AgentEvent } from "@/shared/api/agentTasks";
import { truncateOutput } from "./utils";

export type TraceEvent = Partial<AgentEvent>;
export interface TraceCall {
  id?: string;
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
}
export type TraceRow = TraceEntry & (
  | { kind: "reasoning"; text: string }
  | { kind: "tools"; calls: TraceCall[]; count?: number }
  | { kind: "event"; text: string; detail: string }
);

export interface TraceState {
  rows: TraceRow[];
  sequence: number;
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
const legacyThoughts = new Set(["thinking", "llm_thought", "llm_decision", "llm_start", "llm_complete", "llm_action", "llm_observation"]);
const toolEvents = new Set(["tool_batch_start", "tool_call", "tool_call_start", "tool_result", "tool_call_end", "tool_call_error", "tool_error"]);
export const traceLabels: Record<string, string> = {
  slice_update: "切片更新", note_recorded: "黑板已记录", finding: "新发现", finding_new: "新发现",
  finding_verified: "发现已验证", finding_rejected_fp: "Critic 拦截误报", finding_false_positive: "标记为误报",
  agent_start: "Agent 已启动", agent_complete: "Agent 已完成", task_start: "任务已启动", task_complete: "任务已完成",
  task_error: "任务失败", task_end: "任务结束", task_cancel: "任务已取消", phase_start: "阶段开始", phase_complete: "阶段完成",
};

function addToolEvent(state: TraceState, base: TraceEntry, event: TraceEvent) {
  const { rows, batches, pending } = state;
  const { agent, eventType } = base;
  const data = { ...event.metadata, ...event.payload };
  const callId = stringValue(data.call_id, data.tool_call_id);
  const name = stringValue(event.tool_name, event.tool?.name, data.tool_name, data.name, event.message) || "工具";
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

/** History pages and live frames take the same path. The API orders persisted events by sequence. */
export function reduceTrace(previous: TraceState, events: readonly TraceEvent[]): TraceState {
  const state: TraceState = {
    rows: [...previous.rows], sequence: previous.sequence, reasoning: new Map(previous.reasoning),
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
      agent, timestamp: event.timestamp, eventType,
    };
    if (reasoningEvents.has(eventType)) {
      const channel = eventType === "reasoning_delta" ? "reasoning" : "thinking";
      const channelKey = JSON.stringify([agent, channel]);
      const index = eventType === "thinking_start" ? undefined : state.reasoning.get(channelKey);
      const oldRow = index === undefined ? undefined : state.rows[index];
      const accumulated = stringValue(event.accumulated, data.accumulated);
      const delta = stringValue(event.token, data.delta, data.token, data.content, event.message);
      const text = accumulated || (oldRow?.kind === "reasoning" ? oldRow.text : "") + delta;
      if (oldRow?.kind === "reasoning" && index !== undefined) {
        state.rows[index] = { ...oldRow, text };
      } else {
        state.reasoning.set(channelKey, state.rows.length);
        state.rows.push({ ...base, kind: "reasoning", text });
      }
      if (eventType === "thinking_end") state.reasoning.delete(channelKey);
      continue;
    }
    state.reasoning.delete(JSON.stringify([agent, "reasoning"]));
    state.reasoning.delete(JSON.stringify([agent, "thinking"]));
    if (toolEvents.has(eventType)) {
      addToolEvent(state, base, event);
    } else if (legacyThoughts.has(eventType)) {
      state.rows.push({ ...base, kind: "reasoning", text: stringValue(event.message, data.thought) });
    } else {
      state.rows.push({
        ...base, kind: "event", text: stringValue(event.message, data.title, data.status, event.status),
        detail: preview(Object.keys(data).length ? data : event.finding_id),
      });
    }
  }
  return state;
}
