import { describe, expect, it } from "vitest";
import { emptyTrace, MAX_TRACE_ROWS, prependTrace, reduceTrace, type TraceEvent } from "../trace";

describe("audit trace journal", () => {
  it("restores trimmed pages in order, ignores overlap, and keeps the forward cursor", () => {
    const events = Array.from({ length: MAX_TRACE_ROWS + 503 }, (_, i) => ({
      id: `event-${i + 1}`, sequence: i + 1, type: "info", message: String(i + 1),
    }));
    const latest = reduceTrace(emptyTrace(), events);
    expect(latest.earliestSequence).toBe(504);
    const page = prependTrace(latest, events.slice(3, 505));
    expect(page.rows.map(row => row.key)).toEqual(events.slice(3).map(event => event.id));
    expect(page).toMatchObject({ earliestSequence: 4, trimmed: 3, sequence: events.length });
    expect(prependTrace(page, events.slice(3, 503))).toBe(page);
    const full = prependTrace(page, events.slice(0, 3));
    expect(full.positions.map(p => full.rows[p.row - full.firstRow].key)).toEqual(events.map(event => event.id));
    expect(full).toMatchObject({ earliestSequence: 1, trimmed: 0, sequence: events.length });
    expect(reduceTrace(full, [events[0]]).rows).toEqual(full.rows);
    const live = reduceTrace(full, [{ sequence: events.length + 1, type: "info" }]);
    expect(live.rows).toHaveLength(events.length + 1);
    expect(live.earliestSequence).toBe(1);
    expect(latest.rows).toHaveLength(MAX_TRACE_ROWS);
  });

  it("paginates a partially retained batch from its first visible call", () => {
    const events = [
      { sequence: 1, type: "tool_batch_start", payload: { count: 5 } },
      ...Array.from({ length: 5 }, (_, i) => ({
        sequence: i + 2, type: "tool_call", tool_name: "read", payload: { call_id: String(i) },
      })),
      { sequence: 7, type: "tool_result", tool_name: "read", payload: { call_id: "1", output: "done" } },
    ];
    const partial = reduceTrace({ ...emptyTrace(), capacity: 3 }, events);
    expect(partial.earliestSequence).toBe(4);
    const full = prependTrace(partial, events.slice(0, 3));
    expect(full.positions).toHaveLength(5);
    expect(full.rows).toMatchObject([{ calls: [
      { id: "0" }, { id: "1", output: "done", status: "completed" }, { id: "2" }, { id: "3" }, { id: "4" },
    ] }]);
  });

  it("restores dense legacy token streams when a page has many events but few display rows", () => {
    const events = Array.from({ length: 50 }, (_, i) => ({
      type: "reasoning_delta", sequence: i + 1, agent_id: i % 2 ? "b" : "a", token: String(i % 10),
    }));
    let trace = reduceTrace({ ...emptyTrace(), capacity: 4 }, events);
    expect(trace.earliestSequence).toBeGreaterThan(1);
    while (trace.earliestSequence! > 1) {
      const earlier = events.filter(event => event.sequence < trace.earliestSequence!).slice(-5);
      const previousCursor = trace.earliestSequence!;
      trace = reduceTrace(prependTrace(trace, earlier), []);
      expect(trace.earliestSequence).toBeLessThan(previousCursor);
    }
    expect(trace.rows).toMatchObject([{ agent: "a", text: "02468".repeat(5) }, { agent: "b", text: "13579".repeat(5) }]);
  });

  it("rejoins calls and thoughts across page boundaries and retains later live updates", () => {
    const recent = reduceTrace(emptyTrace(), [
      { sequence: 3, type: "tool_result", tool_name: "read", tool_output: "result" },
      { sequence: 4, type: "thinking_delta", agent_id: "a", token: "B" },
      { type: "thinking_delta", agent_id: "a", token: "C" },
      { type: "thinking_delta", agent_id: "a", token: "D" },
      { sequence: 5, type: "tool_call", tool_name: "write" },
    ]);
    const joined = prependTrace(recent, [
      { sequence: 1, type: "tool_call", tool_name: "read", tool_input: "input" },
      { sequence: 2, type: "thinking_delta", agent_id: "a", token: "A" },
    ]);
    const next = reduceTrace(joined, [
      { sequence: 6, type: "tool_result", tool_name: "write", tool_output: "written" },
      { type: "thinking_delta", agent_id: "a", token: "E" },
    ]);
    expect(next.rows).toMatchObject([
      { calls: [{ status: "completed", input: "input", output: "result" }] },
      { text: "ABCDE", streaming: true },
      { calls: [{ status: "completed", output: "written" }] },
    ]);
    expect(recent.rows[1]).toMatchObject({ text: "BCD" });
  });

  it("recovers a result that updated an older call before its row was evicted", () => {
    const start = { sequence: 1, type: "tool_call", tool_name: "read", tool_input: "file" };
    const recent = reduceTrace(emptyTrace(), [
      start, { sequence: 2, type: "info" }, { sequence: 3, type: "tool_result", tool_name: "read", tool_output: "late result" },
      ...Array.from({ length: MAX_TRACE_ROWS - 1 }, (_, i) => ({ sequence: i + 4, type: "info" })),
    ]);
    expect(recent.earliestSequence).toBe(2);
    const full = prependTrace(recent, [start]);
    expect(full.positions).toHaveLength(MAX_TRACE_ROWS + 1);
    expect(full.rows[0]).toMatchObject({ calls: [{ input: "file", output: "late result", status: "completed" }] });
  });

  it("retains long formatted tool and event data up to the detail safety limit", () => {
    const text = "a".repeat(4_000) + "\nend";
    const input = { path: text };
    const { rows } = reduceTrace(emptyTrace(), [
      { type: "tool_call", tool_name: "read", tool_input: input },
      { type: "tool_result", tool_name: "read", tool_output: text },
      { type: "info", payload: input },
      { type: "tool_result", tool_output: "x".repeat(100_001) },
    ]);
    expect(rows).toMatchObject([
      { calls: [{ input: JSON.stringify(input, null, 2), output: text }] },
      { detail: JSON.stringify(input, null, 2) },
      { calls: [{ output: "x".repeat(100_000) + "\n... (truncated)" }] },
    ]);
  });

  it("keeps the newest rows, expires pending references and updates retained rows in place", () => {
    const trace = reduceTrace(emptyTrace(), [
      { type: "thinking_delta", agent_id: "old", message: "expired" },
      { type: "tool_call", agent_id: "old-tool", tool_name: "read" },
      ...Array.from({ length: MAX_TRACE_ROWS - 2 }, (_, i) => ({ type: "info", message: String(i) })),
      { type: "tool_call", agent_id: "tool", tool_name: "read" },
      { type: "thinking_delta", agent_id: "writer", message: "some " },
    ]);
    expect(trace.trimmed).toBe(2);
    expect(trace.rows).toHaveLength(MAX_TRACE_ROWS);
    expect(trace.rows[0]).toMatchObject({ text: "0" });
    expect(trace.pending.size).toBe(1);
    expect(trace.reasoning.size).toBe(1);
    const updated = reduceTrace(trace, [
      { type: "tool_result", agent_id: "tool", tool_name: "read", tool_output: "ok" },
      { type: "thinking_delta", agent_id: "writer", message: "text" },
    ]);
    expect(updated.positions).toBe(trace.positions);
    expect(updated.rows.slice(-2)).toMatchObject([{ calls: [{ status: "completed", output: "ok" }] }, { text: "some text" }]);
    const next = reduceTrace(updated, [{ type: "thinking_delta", agent_id: "old", message: "fresh" }]);
    expect(next.trimmed).toBe(3);
    expect(new Set(next.rows.map(row => row.key)).size).toBe(MAX_TRACE_ROWS);
    expect(next.rows[next.rows.length - 1]).toMatchObject({ text: "fresh" });
  });

  it("bounds individual calls even within one oversized batch and still pairs retained results", () => {
    const trace = reduceTrace(emptyTrace(), [
      { type: "tool_batch_start" },
      ...Array.from({ length: MAX_TRACE_ROWS + 2 }, (_, i) => ({ type: "tool_call", tool_name: "read", payload: { call_id: String(i) } })),
    ]);
    expect(trace.trimmed).toBe(2);
    expect(trace.positions).toHaveLength(MAX_TRACE_ROWS);
    expect(trace.pending.size).toBe(MAX_TRACE_ROWS);
    const updated = reduceTrace(trace, [{ type: "tool_result", payload: { call_id: "2", output: "retained" } }]);
    const row = updated.rows[0];
    expect(row.kind).toBe("tools");
    if (row.kind === "tools") {
      expect(row.calls).toHaveLength(MAX_TRACE_ROWS);
      expect(row.calls[0]).toMatchObject({ id: "2", output: "retained", status: "completed" });
    }
  });

  it("finalizes each live channel in place and closes only that agent's streams at an event boundary", () => {
    const live = reduceTrace(emptyTrace(), [
      { agent_id: "a", type: "reasoning_delta", message: "partial" },
      { agent_id: "a", type: "thinking_delta", message: "out" },
      { agent_id: "a", type: "thinking_token", token: "put" },
      { agent_id: "b", type: "thinking_delta", message: "other" },
    ]);
    expect(live.rows).toMatchObject([
      { channel: "reasoning", text: "partial", streaming: true }, { channel: "thinking", text: "output", streaming: true },
      { channel: "thinking", streaming: true },
    ]);
    const final = reduceTrace(live, [
      { agent_id: "a", event_type: "thinking", payload: { channel: "reasoning", content: "Final reasoning" } },
      { agent_id: "a", event_type: "thinking", payload: { channel: "thinking" }, message: "Final output" },
    ]);
    expect(final.rows).toMatchObject([
      { key: live.rows[0].key, channel: "reasoning", text: "Final reasoning", streaming: false },
      { key: live.rows[1].key, channel: "thinking", text: "Final output", streaming: false },
      { agent: "b", streaming: true },
    ]);
    expect([...final.reasoning.keys()]).toEqual([JSON.stringify(["b", "thinking"])]);
    const interrupted = reduceTrace(live, [{ agent_id: "a", event_type: "tool_call", tool_name: "read" }]);
    expect(interrupted.rows).toMatchObject([{ streaming: false }, { streaming: false }, { streaming: true }, { kind: "tools" }]);
    expect(interrupted.reasoning.size).toBe(1);
  });

  it("replays persisted thoughts without requiring live deltas", () => {
    const events = [
      { sequence: 2, event_type: "thinking", agent_id: "a", metadata: { channel: "reasoning", content: "Review" } },
      { sequence: 4, event_type: "thinking", agent_id: "a", message: "Summary" },
    ];
    const history = reduceTrace(emptyTrace(), events);
    expect(reduceTrace(history, events).rows).toMatchObject([
      { kind: "reasoning", text: "Review", channel: "reasoning", streaming: false },
      { kind: "reasoning", text: "Summary", channel: "thinking", streaming: false },
    ]);
    expect(history.reasoning.size).toBe(0);
  });

  it("reads finding metadata from the event, payload and nested artifact", () => {
    const { rows } = reduceTrace(emptyTrace(), [
      { event_type: "finding_new", severity: "high", finding_id: "f1" },
      { event_type: "finding_update", payload: { finding_id: "f2", artifact: { verdict: "downgraded", reasoning: "Reviewed bounds" } } },
      { event_type: "finding_verified", payload: { artifact: { finding_id: "f3", verification_tier: "tier_c_static", verification_status: "confirmed" } } },
    ]);
    expect(rows).toMatchObject([
      { severity: "high", findingId: "f1" }, { findingId: "f2", verdict: "downgraded", reasoning: "Reviewed bounds", detail: expect.stringContaining("finding_id") },
      { findingId: "f3", verificationTier: "tier_c_static", verificationStatus: "confirmed" },
    ]);
  });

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
      { id: "one", name: "read_file", status: "failed", input: expect.stringContaining("a.ts"), output: "x".repeat(1000) },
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
