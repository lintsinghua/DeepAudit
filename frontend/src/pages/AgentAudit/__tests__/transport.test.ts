import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient, AUTH_EXPIRED_EVENT, SessionExpiredError } from "@/shared/api/serverClient";
import { getAgentBlackboard, getAgentFindings, getAgentSignals, getAgentSlices, getAgentTree, streamAgentEvents, updateAgentFinding } from "@/shared/api/agentTasks";

afterEach(() => {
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
    expect(get.mock.calls).toEqual([
      ["/agent-tasks/task/findings", { params: filters }],
      ["/agent-tasks/task/slices"],
      ["/agent-tasks/task/signals", { params: { tool_name: "semgrep", triage_status: "pending" } }],
      ["/agent-tasks/task/blackboard", { params: { note_type: "entrypoint" } }],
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

  it("uses the old confirmation spelling only after the server explicitly rejects the new one", async () => {
    const patch = vi.spyOn(apiClient, "patch")
      .mockRejectedValueOnce({ isAxiosError: true, response: { status: 400, data: { detail: "无效的状态: confirmed" } } })
      .mockResolvedValueOnce({ data: { finding_id: "f", status: "verified" } });
    await updateAgentFinding("task", "f", { status: "confirmed" });
    expect(patch.mock.calls.map(([, body]) => body)).toEqual([{ status: "confirmed" }, { status: "verified" }]);
  });
});
