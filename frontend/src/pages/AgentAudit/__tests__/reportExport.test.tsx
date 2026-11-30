import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { apiClient } from "@/shared/api/serverClient";
import ReportExportDialog from "../components/ReportExportDialog";
import { task } from "./fixtures";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("exports raw HTML as text and removes javascript links while preserving safe links", async () => {
  const rawImage = '<img src="invalid" onerror="example()">';
  const rawScript = "<script>example()</script>";
  const markdown = [rawImage, rawScript, "[unsafe](javascript:example)", "[reference](https://example.org/guide)"].join("\n\n");
  let finishMarkdown!: () => void;
  const pending = new Promise<void>(resolve => { finishMarkdown = resolve; });
  vi.spyOn(apiClient, "get").mockImplementationOnce(async () => {
    await pending;
    return { data: markdown };
  }).mockResolvedValue({ data: markdown });
  const download = vi.fn((_blob: Blob) => "blob:report");
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = download;
    static revokeObjectURL = vi.fn();
  });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  render(<ReportExportDialog open onOpenChange={vi.fn()} findings={[]} task={task({ name: rawScript })} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: /^HTML/ }));
  const button = screen.getByRole("button", { name: "下载 HTML" });
  await waitFor(() => expect(button).toBeEnabled());
  // Resolve the initial raw Markdown request after HTML generation has finished.
  await act(async () => { finishMarkdown(); });
  await user.click(button);
  expect(download).toHaveBeenCalledTimes(1);
  const blob = download.mock.calls[0][0];
  expect(blob.type).toBe("text/html");
  const html = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });
  const report = new DOMParser().parseFromString(html, "text/html");
  expect(report.querySelector("script, img[onerror], [onerror]")).toBeNull();
  expect(report.body.textContent).toContain(rawImage);
  expect(report.body.textContent).toContain(rawScript);
  expect(report.body.textContent).toContain("unsafe");
  expect(html).not.toMatch(/javascript:/i);
  expect(report.querySelector('a[href="https://example.org/guide"]')?.textContent).toBe("reference");
});
