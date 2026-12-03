import { useState } from "react";
import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { Tabs } from "@/components/ui/tabs";
import * as api from "@/shared/api/agentTasks";
import { apiClient } from "@/shared/api/serverClient";
import { TraceSection } from "../components/LiveTrace";
import { emptyTrace } from "../trace";
import { task, treeNodes } from "./fixtures";

const audit = task({ id: "abcdef01-2345-6789-abcd-0123456789ab" });
const tree = treeNodes([{ agent_id: "hunter-1", agent_name: "Hunter" }]);

function Trace({ active = true }: { active?: boolean }) {
  const [agent, setAgent] = useState("");
  const [state] = useState(emptyTrace);
  const trace = {
    journal: { getSnapshot: () => state, subscribe: () => () => {}, append: vi.fn() },
    rows: state.rows, connection: "history" as const, error: null, retry: vi.fn(),
  };
  return <Tabs defaultValue="trace">
    <TraceSection active={active} tree={tree} task={audit} trace={trace} running={false}
      findingsById={new Map()} agent={agent} onAgent={setAgent} onFinding={vi.fn()}>{null}</TraceSection>
  </Tabs>;
}

beforeEach(() => {
  vi.stubGlobal("URL", class extends URL {
    static createObjectURL = vi.fn(() => "blob:activity-log");
    static revokeObjectURL = vi.fn();
  });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it.each([
  ["JSON", "json", undefined], ["Markdown", "markdown", undefined],
  ["JSON", "json", "hunter-1"], ["Markdown", "markdown", "hunter-1"],
] as const)("downloads %s (%s) for filter %s", async (label, format, agent) => {
  const blob = new Blob(["activity log"]);
  const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: blob });
  const exportEvents = vi.spyOn(api, "exportAgentEvents");
  const user = userEvent.setup();
  render(<Trace />);
  if (agent) await user.selectOptions(screen.getByRole("combobox", { name: "按 Agent 筛选" }), agent);
  await user.click(screen.getByRole("button", { name: "导出日志" }));
  await user.click(screen.getByRole("menuitem", { name: label }));
  expect(exportEvents).toHaveBeenCalledWith(audit.id, format, agent);
  expect(get).toHaveBeenCalledWith(`/agent-tasks/${audit.id}/events/export`, {
    params: { format, agent_id: agent }, responseType: "blob",
  });
  expect(URL.createObjectURL).toHaveBeenCalledWith(blob);
  const [link] = vi.mocked(HTMLAnchorElement.prototype.click).mock.contexts as HTMLAnchorElement[];
  expect(link.download).toBe(`deepaudit-activity-log-abcdef01.${format === "json" ? "json" : "md"}`);
  expect(link.isConnected).toBe(false);
  expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:activity-log");
});

it("disables export while downloading and allows retry after a failed request", async () => {
  let reject!: (error: Error) => void;
  const pending = new Promise<Blob>((_, fail) => { reject = fail; });
  vi.spyOn(api, "exportAgentEvents").mockReturnValueOnce(pending).mockResolvedValue(new Blob());
  const showError = vi.spyOn(toast, "error").mockReturnValue("export-error");
  const user = userEvent.setup();
  const { rerender } = render(<Trace />);
  const exportButton = () => screen.getByRole("button", { name: "导出日志" });
  await user.click(exportButton());
  await user.click(screen.getByRole("menuitem", { name: "JSON" }));
  expect(exportButton()).toHaveAttribute("aria-busy", "true");
  rerender(<Trace active={false} />);
  rerender(<Trace />);
  expect(exportButton()).toBeDisabled();
  await act(async () => { reject(new Error("offline")); });
  expect(exportButton()).toBeEnabled();
  expect(showError).toHaveBeenCalledWith("操作日志导出失败，请重试。");
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  await user.click(exportButton());
  await user.click(screen.getByRole("menuitem", { name: "Markdown" }));
  expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledOnce();
});
