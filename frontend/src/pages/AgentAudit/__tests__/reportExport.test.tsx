import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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

it("revokes stale previews and uses the selected options for copy, downloads and PDF printing", async () => {
  const report = {
    report_metadata: { project_name: "private-project" },
    summary: { total_findings: 1 },
    findings: [{ title: "Visible finding", description: "Visible explanation", severity: "low",
      suggestion: "private-advice", code_snippet: "private-snippet", file_path: "private-path",
      evidence_chain: [{ step: 1, role: "source", code_snippet: "private-chain", explanation: "Visible evidence" }] }],
  };
  let failRead!: () => void;
  const pending = new Promise<never>((_, reject) => { failRead = () => reject(new Error("offline")); });
  const get = vi.spyOn(apiClient, "get")
    .mockResolvedValueOnce({ data: "# private-project\n\nprivate-snippet" })
    .mockReturnValueOnce(pending)
    .mockResolvedValue({ data: report });
  const download = vi.fn((_blob: Blob) => "blob:report");
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = download;
    static revokeObjectURL = vi.fn();
  });
  let filename = "";
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) { filename = this.download; });
  const user = userEvent.setup();
  const copy = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  render(<ReportExportDialog open onOpenChange={vi.fn()} findings={[]} task={task({ name: "private-task" })} />);
  await screen.findByText("private-snippet");
  await user.click(screen.getByRole("button", { name: "导出选项" }));
  const switches = screen.getAllByRole("switch");
  await user.click(switches[0]);
  expect(screen.queryByText("private-snippet")).toBeNull();
  await user.keyboard("{Control>}c{/Control}{Control>}s{/Control}");
  expect(copy).not.toHaveBeenCalled();
  expect(download).not.toHaveBeenCalled();
  await act(async () => failRead());
  expect(screen.getByRole("button", { name: "复制" })).toBeDisabled();
  await user.click(switches[1]);
  await user.click(switches[2]);
  await user.click(switches[3]);

  for (const format of ["Markdown", "JSON", "HTML"]) {
    await user.click(screen.getByRole("button", { name: new RegExp("^" + format) }));
    await waitFor(() => expect(screen.getByRole("button", { name: /复制|已复制/ })).toBeEnabled());
    await user.keyboard("{Control>}c{/Control}{Control>}s{/Control}");
    const content = copy.mock.lastCall![0];
    expect(content).not.toMatch(/private-/);
    expect(content).toContain("Visible finding");
    expect(content).toContain("Visible evidence");
    if (format === "JSON") expect(content).not.toContain("\n");
    const reader = new FileReader();
    const downloaded = new Promise(resolve => { reader.onload = () => resolve(reader.result); });
    reader.readAsText(download.mock.lastCall![0]);
    expect(await downloaded).toBe(content);
    expect(filename).toBe("audit_report." + (format === "Markdown" ? "md" : format.toLowerCase()));
    if (format === "HTML") {
      await user.click(screen.getByRole("button", { name: /PDF/ }));
      const frame = document.querySelector("iframe");
      expect(frame?.srcdoc).toBe(content);
      expect(frame?.srcdoc).not.toContain('<div class="header-meta">');
      const print = vi.spyOn(frame!.contentWindow!, "print").mockImplementation(() => {});
      fireEvent.load(frame!);
      expect(print).toHaveBeenCalledOnce();
    }
  }
  const reads = get.mock.calls.length;
  await user.click(screen.getByRole("button", { name: /^JSON/ }));
  expect(get).toHaveBeenCalledTimes(reads);
});

it("blocks marked raw-state HTML injection payloads and enforces CSP in exported HTML reports", async () => {
  const payloads = [
    "demo <code><img/src=x onerror=alert(document.title)>",
    "demo <pre><img/src=x onerror=alert(1)>",
    "demo <kbd><img/src=x onerror=alert(1)>",
    "demo <script><img/src=x onerror=alert(1)>",
    "**bold <code><img/src=x onerror=alert(2)>**",
    "- list <code><img/src=x onerror=alert(3)>",
    "> quote <code><img/src=x onerror=alert(4)>",
    "[proto-rel](//evil.example/track)",
    "![proto-rel-img](//evil.example/pixel.png)",
    "![mailto-img](mailto:attacker@example.com)",
  ];
  const markdown = [
    `# DeepAudit Report — ${payloads[0]}`,
    ...payloads.slice(1),
    "````\n```\n<code><img/src=x onerror=alert(5)>\n````",
  ].join("\n\n");

  vi.spyOn(apiClient, "get").mockResolvedValue({ data: markdown });
  const download = vi.fn((_blob: Blob) => "blob:report");
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = download;
    static revokeObjectURL = vi.fn();
  });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

  render(
    <ReportExportDialog
      open
      onOpenChange={vi.fn()}
      findings={[]}
      task={task({ name: payloads[0] })}
    />
  );

  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: /^HTML/ }));
  const button = screen.getByRole("button", { name: "下载 HTML" });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);

  expect(download).toHaveBeenCalledTimes(1);
  const blob = download.mock.calls[0][0];
  const html = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsText(blob);
  });

  const doc = new DOMParser().parseFromString(html, "text/html");
  // Strict CSP must be present in exported HTML head.
  const csp = doc.querySelector('meta[http-equiv="Content-Security-Policy"]')?.getAttribute("content") ?? "";
  expect(csp).toContain("default-src 'none'");

  // No executable or injected elements / event handlers may survive anywhere in the document.
  expect(doc.querySelector("script, iframe, object, embed, form, [onerror], [onload], [onclick]")).toBeNull();
  expect(doc.querySelector('img[src="x"]')).toBeNull();
  expect(doc.querySelector('a[href^="//"]')).toBeNull();
  expect(doc.querySelector('img[src^="//"], img[src^="mailto:"]')).toBeNull();

  // The original literal payload text stays readable as harmless text.
  expect(doc.body.textContent).toContain("<img/src=x onerror=alert(document.title)>");
});

it("sanitizeReportHtml strips disallowed elements and dangerous attributes directly", async () => {
  const { sanitizeReportHtml } = await import("../reportExport");
  const dirty = [
    '<p onclick="evil()">safe text</p>',
    '<img src="https://example.org/ok.png" onerror="evil()" alt="pic">',
    '<img src="javascript:alert(1)" alt="bad-img">',
    '<svg onload="evil()"><script>alert(1)</script></svg>',
    '<iframe src="https://evil.example"></iframe>',
    '<a href="javascript:alert(1)" onclick="evil()">bad link</a>',
    '<a href="https://example.org/doc" style="color:red" onclick="evil()">good link</a>',
  ].join("");

  const clean = sanitizeReportHtml(dirty);
  const doc = new DOMParser().parseFromString(clean, "text/html");
  expect(doc.querySelector("script, svg, iframe, [onclick], [onerror], [onload], [style]")).toBeNull();
  expect(doc.querySelector('img[src="https://example.org/ok.png"]')?.getAttribute("alt")).toBe("pic");
  expect(doc.querySelector('a[href="https://example.org/doc"]')?.getAttribute("rel")).toBe("noopener noreferrer");
  expect(doc.body.textContent).toContain("safe text");
  expect(doc.body.textContent).toContain("bad link");
});

