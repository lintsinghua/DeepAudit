import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.resetModules();
});

function production() {
  vi.stubEnv("PROD", true);
  vi.stubEnv("MODE", "production");
}

it("uses the container URL and updates configuration imported before startup", async () => {
  production();
  const fetch = vi.fn().mockResolvedValue(Response.json({ apiBaseUrl: "https://api.example.test/v2" }));
  vi.stubGlobal("fetch", fetch);
  const { env } = await import("../env");
  const { loadRuntimeConfig } = await import("../runtimeConfig");
  await expect(loadRuntimeConfig()).resolves.toBe("https://api.example.test/v2");
  expect(env.API_BASE_URL).toBe("https://api.example.test/v2");
  expect(fetch).toHaveBeenCalledWith("/runtime-config.json", expect.objectContaining({ cache: "no-store" }));
});

it("waits for runtime config before mounting and uses it for REST and SSE", async () => {
  production();
  const render = vi.fn();
  vi.doMock("react-dom/client", () => ({ createRoot: () => ({ render }) }));
  let finish!: (response: Response) => void;
  const config = new Promise<Response>(resolve => { finish = resolve; });
  const fetch = vi.fn().mockReturnValueOnce(config).mockResolvedValueOnce(new Response("data: {}\n\n"));
  vi.stubGlobal("fetch", fetch);
  vi.stubGlobal("localStorage", jsdom.window.localStorage);
  try {
    const { apiClient } = await import("@/shared/api/serverClient");
    await import("@/app/main");
    expect(render).not.toHaveBeenCalled();
    finish(Response.json({ apiBaseUrl: "/container-api" }));
    await vi.waitFor(() => expect(render).toHaveBeenCalledOnce());
    expect(apiClient.getUri({ url: "/tasks/stats" })).toBe("/container-api/tasks/stats");
    const { streamAgentEvents } = await import("@/shared/api/agentTasks");
    const stream = streamAgentEvents("task");
    await stream.next();
    await stream.return();
    expect(fetch).toHaveBeenLastCalledWith("/container-api/agent-tasks/task/events?after_sequence=0", expect.anything());
  } finally {
    vi.doUnmock("react-dom/client");
  }
});

it.each([
  ["missing file", () => Promise.resolve(new Response(null, { status: 404 }))],
  ["network failure", () => Promise.reject(new TypeError("offline"))],
  ["HTML fallback", () => Promise.resolve(new Response("<html></html>"))],
  ["empty URL", () => Promise.resolve(Response.json({ apiBaseUrl: "  " }))],
])("falls back to the configured build URL on %s", async (_reason, response) => {
  production();
  vi.stubEnv("VITE_API_BASE_URL", "/build-api");
  vi.stubGlobal("fetch", vi.fn(response));
  const { loadRuntimeConfig } = await import("../runtimeConfig");
  await expect(loadRuntimeConfig()).resolves.toBe("/build-api");
});

it.each(["test", "development"])("uses the default API without a config request in %s", async mode => {
  vi.stubEnv("MODE", mode);
  vi.stubEnv("PROD", false);
  vi.stubEnv("VITE_API_BASE_URL", "");
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const { loadRuntimeConfig } = await import("../runtimeConfig");
  await expect(loadRuntimeConfig()).resolves.toBe("/api/v1");
  expect(fetch).not.toHaveBeenCalled();
});
