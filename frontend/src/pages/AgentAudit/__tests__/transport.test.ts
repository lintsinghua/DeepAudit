import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient, AUTH_EXPIRED_EVENT, SessionExpiredError } from "@/shared/api/serverClient";
import { getAgentBlackboard, getAgentFindings, getAgentSignals, getAgentSlices, getAgentTree, listAgentEvents, SSE_IDLE_TIMEOUT_MS, streamAgentEvents, updateAgentFinding } from "@/shared/api/agentTasks";

beforeEach(() => { vi.stubGlobal("localStorage", jsdom.window.localStorage); });
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe("workbench transport", () => {
  it("expires the session and signals a terminal error when the stream returns 401", async () => {
    window.history.replaceState(null, "", "/login");
    sessionStorage.setItem("access_token", "expired");
    const expired = vi.fn();
    window.addEventListener(AUTH_EXPIRED_EVENT, expired, { once: true });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 401 }));
    await expect(streamAgentEvents("task").next()).rejects.toBeInstanceOf(SessionExpiredError);
    expect(expired).toHaveBeenCalledOnce();
    expect(sessionStorage.getItem("access_token")).toBeNull();
    window.history.replaceState(null, "", "/");
  });

  it("uses the pinned v2 read routes and filter names", async () => {
    const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: [] });
    const filters = { verification_tier: "tier_c_static", critic_verdict: "accepted", include_rejected: true };
    await getAgentFindings("task", filters);
    await getAgentSlices("task");
    await getAgentSignals("task", { tool_name: "semgrep", triage_status: "pending" });
    await getAgentBlackboard("task", "entrypoint");
    const signal = new AbortController().signal;
    await listAgentEvents("task", { before_sequence: 37, limit: 500 }, signal);
    expect(get.mock.calls).toEqual([
      ["/agent-tasks/task/findings", { params: filters }],
      ["/agent-tasks/task/slices"],
      ["/agent-tasks/task/signals", { params: { tool_name: "semgrep", triage_status: "pending" } }],
      ["/agent-tasks/task/blackboard", { params: { note_type: "entrypoint" } }],
      ["/agent-tasks/task/events/list", expect.objectContaining({ params: { before_sequence: 37, limit: 500 }, signal })],
    ]);
  });

  it("falls back to the historical tree route only for legacy records on an older server", async () => {
    const get = vi.spyOn(apiClient, "get").mockRejectedValueOnce({ isAxiosError: true, response: { status: 404 } })
      .mockResolvedValueOnce({ data: { nodes: [] } });
    await expect(getAgentTree("old", true)).resolves.toEqual({ nodes: [] });
    expect(get.mock.calls.map(([url]) => url)).toEqual(["/agent-tasks/old/tree", "/agent-tasks/old/agent-tree"]);
    get.mockRejectedValueOnce({ isAxiosError: true, response: { status: 403 } });
    await expect(getAgentTree("old", true)).rejects.toMatchObject({ response: { status: 403 } });
    expect(get).toHaveBeenCalledTimes(3);
  });

  it("decodes fragmented UTF-8, CRLF, named events, multiline data, and legacy data frames", async () => {
    const encoded = new TextEncoder().encode(': heartbeat\r\n\r\nevent: reasoning_delta\r\nid: e\r\ndata: {"payload":\r\ndata: {"content":"输入"}}\r\n\r\ndata:{"type":"task_end","status":"completed"}\n\n');
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (let i = 0; i < encoded.length; i += 3) controller.enqueue(encoded.slice(i, i + 3));
        controller.close();
      },
    });
    vi.stubGlobal("localStorage", { getItem: () => null });
    sessionStorage.setItem("access_token", "test-session");
    const fetch = vi.fn().mockResolvedValue({ ok: true, body: stream });
    vi.stubGlobal("fetch", fetch);
    const events = [];
    for await (const event of streamAgentEvents("task", 7)) events.push(event);
    expect(events).toMatchObject([
      { event_type: "reasoning_delta", id: "e", payload: { content: "输入" } },
      { event_type: "task_end", status: "completed" },
    ]);
    expect(fetch).toHaveBeenCalledWith("/api/v1/agent-tasks/task/events?after_sequence=7", expect.objectContaining({
      headers: expect.objectContaining({ Authorization: "Bearer test-session" }),
    }));
  });

  it("renews the idle deadline on comments and data, then aborts only the stalled connection", async () => {
    vi.useFakeTimers();
    const parent = new AbortController();
    let source!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({ start(controller) { source = controller; } });
    const fetch = vi.fn<typeof globalThis.fetch>().mockResolvedValue(new Response(body));
    vi.stubGlobal("fetch", fetch);
    const stream = streamAgentEvents("task", 0, parent.signal);
    const failure = expect(stream.next()).rejects.toMatchObject({ name: "TimeoutError" });
    const connection = fetch.mock.calls[0][1]!.signal!;
    const encoder = new TextEncoder();
    for (const heartbeat of [": keepalive\n\n", "data: ping\n\n"]) {
      await vi.advanceTimersByTimeAsync(SSE_IDLE_TIMEOUT_MS - 1);
      expect(connection.aborted).toBe(false);
      source.enqueue(encoder.encode(heartbeat));
    }
    await vi.advanceTimersByTimeAsync(SSE_IDLE_TIMEOUT_MS);
    await failure;
    expect(connection.aborted).toBe(true);
    expect(parent.signal.aborted).toBe(false);
  });

  it("cancels a pending stream read and clears its timer on navigation", async () => {
    vi.useFakeTimers();
    const parent = new AbortController();
    const cancel = vi.fn();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(new ReadableStream({ cancel }))));
    const open = vi.fn();
    const failure = expect(streamAgentEvents("task", 0, parent.signal, open).next()).rejects.toMatchObject({ name: "AbortError" });
    await vi.advanceTimersByTimeAsync(0);
    expect(open).toHaveBeenCalledOnce();
    parent.abort();
    await failure;
    expect(cancel).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("uses the old confirmation spelling only after the server explicitly rejects the new one", async () => {
    const patch = vi.spyOn(apiClient, "patch")
      .mockRejectedValueOnce({ isAxiosError: true, response: { status: 400, data: { detail: "无效的状态: confirmed" } } })
      .mockResolvedValueOnce({ data: { finding_id: "f", status: "verified" } });
    await updateAgentFinding("task", "f", { status: "confirmed" });
    expect(patch.mock.calls.map(([, body]) => body)).toEqual([{ status: "confirmed" }, { status: "verified" }]);
  });
});
