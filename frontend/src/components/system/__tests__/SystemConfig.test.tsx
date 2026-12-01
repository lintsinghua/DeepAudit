import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { api } from "@/shared/api/database";
import { apiClient } from "@/shared/api/serverClient";
import * as ssh from "@/shared/api/sshKeys";
import { SystemConfig } from "../SystemConfig";
import { fallbackProviders } from "../providerCatalog";
import type { UserConfigResponse } from "@/shared/api/llmConfig";

const initial: UserConfigResponse = {
  id: "", user_id: "test", created_at: "", envProvider: "openrouter", hasEnvApiKey: true,
  llmConfig: { llmProvider: "openrouter", llmModel: "openrouter/auto", llmApiKey: "" },
  otherConfig: { outputLanguage: "zh-CN" }, allowCustomEndpoints: false,
};

beforeEach(async () => {
  await i18n.changeLanguage("en-US");
  vi.spyOn(api, "getUserConfig").mockResolvedValue(initial);
  vi.spyOn(api, "getDefaultConfig").mockResolvedValue(null);
  vi.spyOn(api, "getLLMProviders").mockRejectedValue(new Error("offline"));
  vi.spyOn(api, "updateUserConfig").mockImplementation(async patch => ({ ...initial, ...patch }));
  vi.spyOn(api, "testLLMConnection").mockResolvedValue({ success: true, message: "OK" });
  vi.spyOn(ssh, "getSSHKey").mockResolvedValue({ has_key: false });
});
afterEach(() => { vi.restoreAllMocks(); });

async function openSettings() {
  render(<SystemConfig />);
  await screen.findByText("LLM Configured (Server Env)");
  return userEvent.setup();
}

async function choose(label: string, name: RegExp) {
  const select = screen.getByRole("combobox", { name: label });
  // jsdom has no scrolling layout. Radix focuses and scrolls the active option.
  HTMLElement.prototype.scrollIntoView ??= () => {};
  fireEvent.keyDown(select, { key: "ArrowDown" });
  const option = await screen.findByRole("option", { name });
  fireEvent.click(option);
}

it("returns null only for a missing configuration and propagates server and network failures", async () => {
  vi.mocked(api.getUserConfig).mockRestore();
  const get = vi.spyOn(apiClient, "get").mockRejectedValueOnce({ isAxiosError: true, response: { status: 404 } });
  await expect(api.getUserConfig()).resolves.toBeNull();
  for (const error of [{ isAxiosError: true, response: { status: 503 } }, new Error("offline")]) {
    get.mockRejectedValueOnce(error);
    await expect(api.getUserConfig()).rejects.toBe(error);
  }
});

it("blocks both save controls after a failed load and restores the saved settings on retry", async () => {
  vi.mocked(api.getUserConfig).mockRejectedValueOnce(new Error("offline"));
  const user = userEvent.setup();
  render(<SystemConfig />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load your saved settings");
  fireEvent.change(screen.getByLabelText("Model name (optional)"), { target: { value: "unsaved" } });
  for (const button of screen.getAllByRole("button", { name: /^Save/i })) {
    expect(button).toBeDisabled();
    await user.click(button);
  }
  expect(api.updateUserConfig).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText("LLM Configured (Server Env)");
  expect(screen.getByLabelText("Model name (optional)")).toHaveValue("openrouter/auto");
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.change(screen.getByLabelText("Model name (optional)"), { target: { value: "new-model" } });
  expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
});

it("tests OpenRouter with the environment key and consumes a server-supplied catalog", async () => {
  expect(new Set(fallbackProviders.map(provider => provider.id)).size).toBe(20);
  const provider = fallbackProviders.find(provider => provider.id === "openrouter")!;
  vi.mocked(api.getLLMProviders).mockResolvedValue({ providers: [{ ...provider, models: ["catalog-model"] }] });
  const user = await openSettings();
  await user.click(screen.getByRole("button", { name: "catalog-model" }));
  await user.click(screen.getByRole("button", { name: "Test Connection" }));
  expect(api.testLLMConnection).toHaveBeenCalledWith({
    provider: "openrouter", apiKey: "", model: "catalog-model", baseUrl: "", reasoningEffort: "", customHeaders: "",
  });
  fireEvent.change(screen.getByLabelText("API base URL (optional)"), { target: { value: "https://relay.example/v1" } });
  expect(screen.getByRole("button", { name: "Test Connection" })).toBeDisabled();
});

it.each([
  ["Analysis parameters", "Maximum files to analyze", "8", { maxAnalyzeFiles: 8 }],
  ["Git integration", "GitHub token (optional)", "personal-token", { githubToken: "personal-token" }],
] as const)("saves only otherConfig after editing %s", async (tab, field, value, expected) => {
  const user = await openSettings();
  await user.click(screen.getByRole("tab", { name: tab }));
  fireEvent.change(screen.getByLabelText(field), { target: { value } });
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(api.updateUserConfig).toHaveBeenCalledWith({ otherConfig: expect.objectContaining(expected) });
});

it("preserves provider drafts, validates relay headers and sends only the LLM section", async () => {
  const user = await openSettings();
  await choose("Select LLM provider", /Custom Relay/);
  expect(screen.getByLabelText("Model name (optional)")).toHaveValue("");
  fireEvent.change(screen.getByLabelText("API Base URL *"), { target: { value: "https://relay.example/v1" } });
  expect(screen.queryByText("LLM Configured (Server Env)")).toBeNull();
  expect(screen.getByRole("note")).toHaveTextContent("MODEL_ALLOWED_ENDPOINTS");
  fireEvent.change(screen.getByLabelText("API Key"), { target: { value: "relay-key" } });
  const headers = screen.getByLabelText("Custom headers (optional JSON)");
  fireEvent.change(headers, { target: { value: "[]" } });
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(api.updateUserConfig).not.toHaveBeenCalled();
  expect(headers).toHaveAttribute("aria-invalid", "true");
  const customHeaders = '{"X-Tenant":"qa"}';
  fireEvent.change(headers, { target: { value: customHeaders } });
  await choose("Reasoning effort", /^High$/);
  await choose("Select LLM provider", /OpenRouter/);
  expect(screen.getByLabelText("Model name (optional)")).toHaveValue("openrouter/auto");
  expect(screen.getByLabelText("API Key")).toHaveValue("");
  await choose("Select LLM provider", /Custom Relay/);
  expect(headers).toHaveValue(customHeaders);
  await user.click(screen.getByRole("button", { name: "Test Connection" }));
  expect(api.testLLMConnection).toHaveBeenCalledWith(expect.objectContaining({
    provider: "openai_compatible", apiKey: "relay-key", reasoningEffort: "high", customHeaders,
  }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(api.updateUserConfig).toHaveBeenCalledWith({ llmConfig: expect.objectContaining({
    llmProvider: "openai_compatible", llmReasoningEffort: "high", llmCustomHeaders: customHeaders,
  }) });
  await waitFor(() => expect(screen.queryByRole("button", { name: "Save" })).toBeNull());
});

it("uses the Ollama URL for testing and persists it alongside other edits", async () => {
  const user = await openSettings();
  await choose("Select LLM provider", /Ollama/);
  const url = "http://host.docker.internal:11434/v1";
  fireEvent.change(screen.getByLabelText("Ollama Base URL"), { target: { value: url } });
  await user.click(screen.getByRole("button", { name: "Test Connection" }));
  expect(api.testLLMConnection).toHaveBeenCalledWith(expect.objectContaining({ provider: "ollama", baseUrl: url, apiKey: "" }));
  await user.click(screen.getByRole("tab", { name: "Analysis parameters" }));
  fireEvent.change(screen.getByLabelText("Maximum files to analyze"), { target: { value: "12" } });
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(api.updateUserConfig).toHaveBeenCalledWith({
    llmConfig: expect.objectContaining({ llmProvider: "ollama", ollamaBaseUrl: url, llmBaseUrl: "" }),
    otherConfig: expect.objectContaining({ maxAnalyzeFiles: 12 }),
  });
});
