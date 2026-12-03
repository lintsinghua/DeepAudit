import i18n from "@/i18n";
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
  order: number;
  agent: string;
  timestamp?: string;
  eventType: string;
}
type Channel = "reasoning" | "thinking";
export type TraceRow = TraceEntry & (
  | { kind: "reasoning"; text: string; streaming?: boolean; channel?: Channel; lastOrder?: number }
  | { kind: "tools"; calls: TraceCall[]; count?: number; batchId?: string; firstCall?: number }
  | { kind: "event"; text: string; detail: string; severity?: string; findingId?: string;
      verdict?: string; verificationTier?: string; verificationStatus?: string; artifactType?: string; reasoning?: string }
);

export const MAX_TRACE_ROWS = 2000;
const MAX_DETAIL_CHARS = 100_000;
// A batch header, call and result can all contribute to one displayed position.
const FRAMES_PER_POSITION = 3;

// Absolute row and call indices stay valid as the window slides.
export interface TracePosition { row: number; call?: number; agent: string; order: number }
type ToolPosition = TracePosition & { call: number };
// Keep the formatted inputs to the reducer so a page boundary can fall inside a tool call or thought.
type TraceFrame = TraceRow & { sequence?: number; absoluteText?: boolean };
export interface TraceState {
  rows: TraceRow[];
  positions: TracePosition[];
  frames: TraceFrame[];
  capacity: number;
  earliestSequence: number | null;
  firstRow: number;
  trimmed: number;
  sequence: number;
  order: number;
  reasoning: Map<string, number>;
  pending: Map<string, ToolPosition[]>;
}

export function emptyTrace(): TraceState {
  return {
    rows: [], positions: [], frames: [], capacity: MAX_TRACE_ROWS, earliestSequence: null,
    firstRow: 0, trimmed: 0, sequence: 0, order: 0, reasoning: new Map(), pending: new Map(),
  };
}

const stringValue = (...values: unknown[]): string =>
  values.find((value): value is string => typeof value === "string" && value.length > 0) ?? "";

function formatContent(value: unknown) {
  if (value == null) return "";
  return truncateOutput(typeof value === "string" ? value : JSON.stringify(value, null, 2), MAX_DETAIL_CHARS);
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

function formatFrame(event: TraceEvent, eventType: string, order: number): TraceFrame {
  const data = { ...event.metadata, ...event.payload };
  const base = {
    key: event.id || (event.sequence ? `seq-${event.sequence}` : `row-${order}`), order,
    agent: stringValue(event.agent_id, data.agent_id, event.agent_name, data.agent_name, data.agent),
    timestamp: event.timestamp, eventType, sequence: event.sequence,
  };
  if (reasoningEvents.has(eventType) || eventType === "thinking") {
    const channel = eventType === "reasoning_delta" || (eventType === "thinking" && data.channel === "reasoning") ? "reasoning" : "thinking";
    const accumulated = eventType === "thinking"
      ? stringValue(data.content, event.message, data.thought, event.accumulated)
      : stringValue(event.accumulated, data.accumulated);
    return { ...base, kind: "reasoning", channel, streaming: eventType !== "thinking" && eventType !== "thinking_end",
      absoluteText: !!accumulated, text: accumulated || stringValue(event.token, data.delta, data.token, data.content, event.message) };
  }
  if (legacyThoughts.has(eventType)) {
    return { ...base, kind: "reasoning", text: stringValue(event.message, data.thought), streaming: false };
  }
  if (toolEvents.has(eventType)) {
    const batchId = stringValue(data.batch_id);
    if (eventType === "tool_batch_start") {
      return { ...base, kind: "tools", calls: [], batchId, count: typeof data.count === "number" ? data.count : undefined };
    }
    const duration = event.tool_duration_ms ?? event.tool?.duration_ms ?? data.duration_ms;
    return { ...base, kind: "tools", batchId, calls: [{
      id: stringValue(data.call_id, data.tool_call_id) || undefined,
      name: stringValue(event.tool_name, event.tool?.name, data.tool_name, data.name, event.message) || i18n.t("agent:tools"),
      status: eventType === "tool_call" || eventType === "tool_call_start" ? "running"
        : eventType.includes("error") || data.is_error === true ? "failed" : "completed",
      started: event.timestamp, duration: typeof duration === "number" ? duration : undefined,
      input: formatContent(event.tool_input ?? event.tool?.input ?? data.input ?? data.arguments ?? data.input_preview),
      output: formatContent(event.tool_output ?? event.tool?.output ?? data.output ?? data.result ?? data.output_preview ?? data.preview),
    }] };
  }
  const artifact: Record<string, unknown> = data.artifact && typeof data.artifact === "object" && !Array.isArray(data.artifact)
    ? data.artifact as Record<string, unknown> : {};
  return {
    ...base, kind: "event", text: stringValue(event.message, data.title, artifact.title, data.status, event.status),
    detail: formatContent(Object.keys(data).length ? data : event.finding_id),
    reasoning: stringValue(data.reasoning, data.critic_reasoning, artifact.reasoning, artifact.critic_reasoning) || undefined,
    severity: stringValue(event.severity, data.severity, artifact.severity, artifact.calibrated_severity) || undefined,
    findingId: stringValue(data.finding_id, artifact.finding_id, event.finding_id) || undefined,
    verdict: stringValue(event.verdict, data.verdict, artifact.verdict, data.critic_verdict, artifact.critic_verdict) || undefined,
    verificationTier: stringValue(event.verification_tier, data.verification_tier, artifact.verification_tier) || undefined,
    verificationStatus: stringValue(event.verification_status, data.verification_status, artifact.verification_status) || undefined,
    artifactType: stringValue(data.artifact_type, artifact.artifact_type) || undefined,
  };
}

function addToolEvent(state: TraceState, added: TracePosition[], frame: Extract<TraceFrame, { kind: "tools" }>) {
  const { rows, pending, firstRow } = state;
  const { agent, batchId } = frame;
  const incoming = frame.calls[0];
  if (!incoming) { rows.push(frame); return; }
  const starting = incoming.status === "running";
  const callKey = JSON.stringify([agent, incoming.id || incoming.name]);
  const queue = pending.get(callKey) ?? [];
  const match = starting ? undefined : queue[0];
  const tail = rows[rows.length - 1];
  // Only adjacent calls share a display group. Results always update the original call.
  const sameBatch = tail?.kind === "tools" && tail.batchId !== undefined && tail.agent === agent && (!batchId || tail.batchId === batchId);
  const index = match ? match.row - firstRow : sameBatch ? rows.length - 1 : rows.length;
  if (index === rows.length) rows.push({ ...frame, batchId: undefined, calls: [] });
  const batch = rows[index];
  if (batch.kind !== "tools") return;
  const calls = [...batch.calls];
  const offset = batch.firstCall ?? 0;
  const position = match ? match.call - offset : calls.length;
  const previous = calls[position];
  const elapsed = previous?.started && frame.timestamp ? Date.parse(frame.timestamp) - Date.parse(previous.started) : NaN;
  calls[position] = previous ? {
    ...incoming, name: previous.name, started: previous.started ?? frame.timestamp,
    duration: incoming.duration ?? (elapsed >= 0 ? elapsed : undefined), input: previous.input || incoming.input,
  } : incoming;
  rows[index] = { ...batch, calls };
  if (!match) {
    const entry = { row: firstRow + index, call: offset + position, agent, order: frame.order };
    added.push(entry);
    if (starting) pending.set(callKey, [...queue, entry]);
  } else if (queue.length > 1) pending.set(callKey, queue.slice(1));
  else pending.delete(callKey);
  if (batch.count && offset + calls.length >= batch.count && calls.every(item => item.status !== "running")) {
    rows[index].batchId = undefined;
  }
}

function trimWindow(state: TraceState) {
  const { rows, positions, capacity } = state;
  if (rows.length <= capacity && positions.length <= capacity) return;

  let dropped = Math.max(0, positions.length - capacity);
  // Bound both displayed entries (including individual calls) and empty batch headers.
  const firstRow = Math.max(state.firstRow + rows.length - capacity, dropped ? positions[dropped].row : state.firstRow);
  while (dropped < positions.length && positions[dropped].row < firstRow) dropped++;
  state.positions = positions.slice(dropped);
  state.trimmed += dropped;
  state.rows = rows.slice(firstRow - state.firstRow);
  state.firstRow = firstRow;

  const first = state.positions[0];
  const firstCall = first?.row === firstRow ? first.call ?? 0 : 0;
  const head = state.rows[0];
  if (head?.kind === "tools" && firstCall > (head.firstCall ?? 0)) {
    state.rows[0] = { ...head, calls: head.calls.slice(firstCall - (head.firstCall ?? 0)), firstCall };
  }
  const firstOrder = firstCall ? first.order : head.order;
  state.frames = state.frames.slice(Math.max(0, firstOrder - state.frames[0].order));
  state.earliestSequence = state.frames.find(frame => frame.sequence != null)?.sequence ?? (state.sequence ? state.sequence + 1 : null);
  for (const [key, row] of state.reasoning) if (row < firstRow) state.reasoning.delete(key);
  for (const [key, queue] of state.pending) {
    const firstKept = queue.findIndex(p => p.row > firstRow || (p.row === firstRow && p.call >= firstCall));
    if (firstKept < 0) state.pending.delete(key);
    else if (firstKept > 0) state.pending.set(key, queue.slice(firstKept));
  }
}

function closeStream(state: TraceState, key: string) {
  const index = state.reasoning.get(key);
  if (index === undefined) return;
  const row = state.rows[index - state.firstRow];
  if (row.kind === "reasoning") state.rows[index - state.firstRow] = { ...row, streaming: false };
  state.reasoning.delete(key);
}

function applyFrame(state: TraceState, added: TracePosition[], frame: TraceFrame, foldTokens = false) {
  const { agent, eventType, order } = frame;
  state.frames.push(frame);
  state.order = order + 1;
  if (frame.kind === "reasoning" && frame.channel) {
    const channelKey = JSON.stringify([agent, frame.channel]);
    if (eventType === "thinking_start") closeStream(state, channelKey);
    const rowId = state.reasoning.get(channelKey);
    const index = rowId === undefined ? -1 : rowId - state.firstRow;
    const row = state.rows[index];
    if (row?.kind === "reasoning") {
      let lastOrder = order;
      const lastIndex = (row.lastOrder ?? row.order) - state.frames[0].order;
      const last = state.frames[lastIndex];
      // Transient tokens can be folded across agents. Durable tokens can share a frame
      // only when adjacent, so an intervening persisted event remains a valid page boundary.
      const adjacent = lastIndex === state.frames.length - 2;
      if (foldTokens && frame.streaming && last?.kind === "reasoning" && (
        (frame.sequence == null && last.sequence == null) || (adjacent && frame.sequence != null && last.sequence != null)
      )) {
        state.frames[lastIndex] = { ...last, text: frame.absoluteText ? frame.text : last.text + frame.text,
          absoluteText: frame.absoluteText || last.absoluteText };
        state.frames.pop();
        state.order = order;
        lastOrder = last.order;
      }
      state.rows[index] = { ...row, text: frame.absoluteText ? frame.text : row.text + frame.text, streaming: frame.streaming, lastOrder };
    } else {
      const row = state.firstRow + state.rows.length;
      added.push({ row, agent, order });
      if (frame.streaming) state.reasoning.set(channelKey, row);
      state.rows.push(frame);
    }
    if (!frame.streaming) state.reasoning.delete(channelKey);
    return;
  }
  closeStream(state, JSON.stringify([agent, "reasoning"]));
  closeStream(state, JSON.stringify([agent, "thinking"]));
  if (frame.kind === "tools") {
    addToolEvent(state, added, frame);
  } else {
    added.push({ row: state.firstRow + state.rows.length, agent, order });
    state.rows.push(frame);
  }
}

// A separate source limit bounds legacy journals that persist interleaved reasoning tokens.
function boundTrace(state: TraceState): TraceState {
  trimWindow(state);
  if (state.frames.length <= FRAMES_PER_POSITION * state.capacity) return state;
  const tail = state.frames.slice(-2 * state.capacity);
  const rebuilt = { ...emptyTrace(), capacity: state.capacity, sequence: state.sequence,
    earliestSequence: tail.find(frame => frame.sequence != null)?.sequence ?? (state.sequence ? state.sequence + 1 : null),
    trimmed: state.trimmed + state.positions.filter(position => position.order < tail[0].order).length };
  for (const frame of tail) applyFrame(rebuilt, rebuilt.positions, frame);
  trimWindow(rebuilt);
  return rebuilt;
}

/** History pages and live frames take the same path. The API orders persisted events by sequence. */
export function reduceTrace(previous: TraceState, events: readonly TraceEvent[], holdWindow = false): TraceState {
  if (!events.length && previous.rows.length <= previous.capacity && previous.positions.length <= previous.capacity
    && previous.frames.length <= FRAMES_PER_POSITION * previous.capacity) return previous;
  const state = {
    ...previous, rows: previous.rows.slice(), frames: previous.frames.slice(),
    reasoning: new Map(previous.reasoning), pending: new Map(previous.pending),
  };
  const added: TracePosition[] = [];
  for (const event of events) {
    const eventType = event.event_type || event.type;
    if (!eventType || (event.sequence && event.sequence <= state.sequence)) continue;
    if (event.sequence) {
      state.sequence = event.sequence;
      state.earliestSequence ??= event.sequence;
    }
    if (eventType !== "heartbeat" && eventType !== "timeout") applyFrame(state, added, formatFrame(event, eventType, state.order), true);
  }
  if (added.length) state.positions = previous.positions.concat(added);
  return holdWindow ? state : boundTrace(state);
}

export function prependTrace(previous: TraceState, olderEvents: readonly TraceEvent[]): TraceState {
  const older = olderEvents.filter((event): event is TraceEvent & { sequence: number } =>
    event.sequence != null && (previous.earliestSequence == null || event.sequence < previous.earliestSequence));
  if (!older.length) return previous;
  const state = emptyTrace();
  state.earliestSequence = older[0].sequence;
  state.sequence = Math.max(previous.sequence, older[older.length - 1].sequence);
  // Allocate earlier ordinals backwards so existing positions and live-only keys stay stable.
  const prefix: TraceFrame[] = [];
  let order = previous.frames[0]?.order ?? previous.order;
  for (let i = older.length - 1; i >= 0; i--) {
    const event = older[i];
    const type = event.event_type || event.type;
    if (type && type !== "heartbeat" && type !== "timeout") prefix.push(formatFrame(event, type, --order));
  }
  for (const frame of prefix.reverse()) applyFrame(state, state.positions, frame);
  for (const frame of previous.frames) applyFrame(state, state.positions, frame);
  // Leave one fetched page of room for live traffic while the reader inspects it.
  state.capacity = Math.max(previous.capacity, state.rows.length, state.positions.length,
    Math.ceil(state.frames.length / FRAMES_PER_POSITION)) + older.length;
  state.trimmed = Math.max(0, previous.trimmed - Math.max(0, state.positions.length - previous.positions.length));
  return state;
}
