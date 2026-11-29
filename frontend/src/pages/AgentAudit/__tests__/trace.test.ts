import { describe, expect, it } from "vitest";
import { emptyTrace, reduceTrace, type TraceEvent } from "../trace";

describe("audit trace journal", () => {
  it("assembles interleaved reasoning per agent and per channel across history and live frames", () => {
    const history = reduceTrace(emptyTrace(), [
      { sequence: 1, event_type: "reasoning_delta", agent_id: "a", payload: { content: "check " } },
      { sequence: 2, event_type: "reasoning_delta", agent_id: "b", payload: { content: "routes" } },
    ]);
    const trace = reduceTrace(history, [
      { sequence: 2, type: "reasoning_delta", agent_id: "b", payload: { delta: "replayed" } },
      { sequence: 3, type: "thinking_delta", agent_id: "a", message: "summary" },
      { sequence: 4, type: "reasoning_delta", agent_id: "a", payload: { delta: "bounds" } },
      { sequence: 5, type: "heartbeat" },
    ]);
    expect(trace.rows).toMatchObject([
      { kind: "reasoning", agent: "a", text: "check bounds" },
      { kind: "reasoning", agent: "b", text: "routes" },
      { kind: "reasoning", agent: "a", text: "summary" },
    ]);
    expect(trace.sequence).toBe(5);
    expect(history.rows[0]).toMatchObject({ text: "check " });
  });

  it("pairs parallel calls by agent and call ID when results arrive in reverse order", () => {
    const frames: TraceEvent[] = [
      { event_type: "tool_batch_start", payload: { count: 2 } },
      { event_type: "tool_call", message: "read_file", payload: { call_id: "one", input: { path: "a.ts" } } },
      { event_type: "tool_call", message: "read_file", payload: { call_id: "two", input: { path: "b.ts" } } },
      { agent_id: "b", event_type: "tool_call", tool_name: "read_file", payload: { call_id: "one" } },
      { event_type: "tool_result", message: "read_file", payload: { call_id: "two", result: "second", duration_ms: 14 } },
      { event_type: "tool_result", message: "read_file", payload: { call_id: "one", result: "x".repeat(1000), is_error: true } },
    ];
    const trace = reduceTrace(emptyTrace(), frames.map((frame, index) => ({ sequence: index + 1, agent_id: "a", ...frame })));
    expect(trace.rows).toHaveLength(2);
    expect(trace.rows[0]).toMatchObject({ kind: "tools", count: 2, calls: [
      { id: "one", name: "read_file", status: "failed", input: expect.stringContaining("a.ts"), output: expect.stringContaining("(truncated)") },
      { id: "two", status: "completed", output: "second", duration: 14 },
    ] });
    expect(trace.rows[1]).toMatchObject({ agent: "b", calls: [{ id: "one", status: "running" }] });
    expect(trace.pending.size).toBe(1);
  });

  it("retains slice, note and finding events even when only a structured payload is present", () => {
    const events = [
      { event_type: "slice_update", payload: { slice_id: "s1", status: "skipped_budget" } },
      { event_type: "note_recorded", payload: { note_key: "middleware" } },
      { event_type: "finding_new", finding_id: "f1" },
      { event_type: "finding_verified", finding_id: "f1" },
      { event_type: "finding_rejected_fp", payload: { finding_id: "f2" } },
    ];
    const { rows } = reduceTrace(emptyTrace(), events);
    expect(rows.map(item => item.eventType)).toEqual(events.map(item => item.event_type));
    expect(rows[0]).toMatchObject({ kind: "event", text: "skipped_budget", detail: expect.stringContaining("s1") });
    expect(rows[4]).toMatchObject({ detail: expect.stringContaining("f2") });
  });

  it("replays v1 thinking, tool envelopes, findings and phase changes", () => {
    const metadata = { agent_name: "legacy" };
    const base = emptyTrace();
    const events = [
      { type: "thinking_start" },
      { type: "thinking_token", metadata: { ...metadata, token: "read " } },
      { type: "thinking_token", token: "file" },
      { type: "thinking_end", accumulated: "read file" },
      { type: "tool_call_start", tool: { name: "read", input: { file: "index.ts" } } },
      { type: "tool_call_end", tool: { name: "read", output: "ok", duration_ms: 0 } },
      { type: "phase_complete", message: "分析完成" },
      { type: "finding", metadata: { ...metadata, title: "Review item" } },
      { type: "llm_thought", message: "done" }, { type: "task_end", status: "completed" },
    ];
    const trace = reduceTrace(base, events.map(event => ({ metadata, ...event })));
    expect(trace.rows).toHaveLength(6);
    expect(trace.rows[0]).toMatchObject({ agent: "legacy", text: "read file" });
    expect(trace.rows[1]).toMatchObject({ calls: [{ name: "read", output: "ok", duration: 0, status: "completed" }] });
    expect(trace.rows[3]).toMatchObject({ text: "Review item" });
    expect(trace.rows[4]).toMatchObject({ kind: "reasoning" });
    expect(trace.rows[5]).toMatchObject({ eventType: "task_end", text: "completed" });
  });
});
