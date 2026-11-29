import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import * as api from "@/shared/api/agentTasks";
import { finding, task, treeNodes } from "./fixtures";
import AgentAuditPage from "../index";
import { EvidenceChainViewer } from "../components/FindingsPanel";
import { elapsedTime, findingGroup, isV2Task, locationLabel, orderedEvidence, percent, tierLabel, verdictLabel } from "../workbench";

vi.mock("@/shared/api/agentTasks", async importOriginal => ({
  ...await importOriginal<typeof api>(),
  getAgentTask: vi.fn(), getAgentFindings: vi.fn(), getAgentTree: vi.fn(), getAgentSlices: vi.fn(),
  getAgentBlackboard: vi.fn(), getAgentSignals: vi.fn(), getAgentEvents: vi.fn(), updateAgentFinding: vi.fn(),
  streamAgentEvents: vi.fn(),
}));
afterEach(cleanup);

describe("audit presentation", () => {
  it("treats unversioned records as historical, including previously verified findings", () => {
    expect(isV2Task({})).toBe(false);
    expect(isV2Task(task({ engine_version: "v1" }))).toBe(false);
    expect(isV2Task(task())).toBe(true);
    expect(findingGroup(finding({ is_verified: true }), true)).toBe("confirmed");
    expect(findingGroup(finding({ is_verified: true }), false)).toBe("review");
    expect(tierLabel(undefined, true)).toBe("Legacy v1");
  });

  it("requires both a confirmed tier and a positive Critic verdict", () => {
    for (const tier of ["tier_a_poc", "tier_b_script", "tier_c_static"] as const) {
      for (const verdict of ["accepted", "downgraded"] as const) {
        expect(findingGroup(finding({ verification_tier: tier, critic_verdict: verdict }), false)).toBe("confirmed");
      }
      expect(findingGroup(finding({ verification_tier: tier, critic_verdict: null }), false)).toBe("review");
      expect(findingGroup(finding({ verification_tier: tier, critic_verdict: "rejected_fp" }), false)).toBe("rejected");
    }
    expect(tierLabel("tier_b_script")).toContain("Tier B");
    expect(tierLabel("unverified")).toBe("待验证");
    expect(verdictLabel("rejected_fp")).toBe("拦截误报");
    expect(verdictLabel(null)).toBe("待审查");
    expect(percent(0, 0)).toBeNull();
    expect(percent(11, 10)).toBe(100);
    expect(percent(1, 4)).toBe(25);
    expect(elapsedTime(task(), 0)).toBe("1m 5s");
    expect(elapsedTime(task({ started_at: null }), 0)).toBe("—");
  });

  it("orders cross-file evidence without mutating it and expands escaped, numbered source", async () => {
    const steps = [
      { step: 2, role: "sink", file_path: "b.ts", line_start: 12, line_end: 13, code_snippet: "const text = '<input>';\nreturn text;" },
      { step: 1, role: "source", file_path: "a.ts", line_start: 2, line_end: 2, symbol: "name", explanation: "传入字段" },
    ];
    expect(orderedEvidence(steps).map(item => item.step)).toEqual([1, 2]);
    expect(steps[0].step).toBe(2);
    expect(locationLabel(null)).toBe("");
    expect(locationLabel("a.ts", 2, 2)).toBe("a.ts:2");
    render(<EvidenceChainViewer steps={steps} />);
    const entries = screen.getAllByRole("listitem");
    expect(entries[0]).toHaveTextContent("Source");
    expect(entries[1]).toHaveTextContent("b.ts:12-13");
    const summary = screen.getByText("查看代码");
    await userEvent.click(summary);
    expect(summary.parentElement).toHaveAttribute("open");
    expect(within(entries[1]).getByText("13")).toBeVisible();
    expect(entries[1].querySelector("input")).toBeNull();
  });
});

const renderTask = () => render(<MemoryRouter initialEntries={["/agent-audit/task"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
  <Routes><Route path="/agent-audit/:taskId" element={<AgentAuditPage />} /></Routes>
</MemoryRouter>);

describe("workbench route", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(api.getAgentTask).mockResolvedValue(task());
    vi.mocked(api.getAgentFindings).mockResolvedValue([finding({ is_verified: true })]);
    vi.mocked(api.getAgentEvents).mockResolvedValue([]);
    vi.mocked(api.getAgentTree).mockResolvedValue({
      task_id: "task", root_agent_id: "one", total_agents: 1, running_agents: 0,
      completed_agents: 1, failed_agents: 0, total_findings: 1,
      nodes: treeNodes([{ agent_id: "one", agent_name: "Review Agent", role: "critic", slice_id: "slice" }]),
    });
    vi.mocked(api.getAgentSlices).mockResolvedValue([]);
    vi.mocked(api.getAgentSignals).mockResolvedValue([]);
    vi.mocked(api.getAgentBlackboard).mockResolvedValue([]);
  });

  it("renders historical findings, tree and events read-only without querying v2 collections", async () => {
    vi.mocked(api.getAgentTask).mockResolvedValue(task({ engine_version: "v1" }));
    vi.mocked(api.getAgentEvents).mockResolvedValue([{
      id: "history", task_id: "task", event_type: "phase_start", phase: null, sequence: 1, message: "历史执行事件",
      metadata: { agent_name: "Review Agent" }, tool_name: null, tool_duration_ms: null, finding_id: null, timestamp: "2026-01-01T00:00:00Z",
    }]);
    renderTask();
    expect(await screen.findByText("历史 v1 记录 (只读)")).toBeVisible();
    expect(await screen.findByText("校验缺失")).toBeVisible();
    expect(screen.queryByRole("button", { name: "确认漏洞" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "审计切片" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "攻击面与安全黑板" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "SAST 信号消化池" })).toBeNull();
    expect(api.getAgentSlices).not.toHaveBeenCalled();
    expect(api.getAgentBlackboard).not.toHaveBeenCalled();
    expect(api.getAgentSignals).not.toHaveBeenCalled();
    expect(api.streamAgentEvents).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: /Review Agent/ }));
    expect(screen.getByRole("tab", { name: "实时执行流" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText("按 Agent 筛选")).toHaveValue("one");
    expect(screen.getByText("历史执行事件")).toBeVisible();
  });

  it("loads rejected findings, shows measured coverage, and persists a human disposition", async () => {
    const confirmed = finding({ verification_tier: "tier_c_static", critic_verdict: "accepted" });
    const rejected = finding({ id: "fp", title: "已检查的信号", critic_verdict: "rejected_fp", critic_confidence: 0, critic_reasoning: "已有校验", counter_evidence: [{ check: "validator" }] });
    vi.mocked(api.getAgentFindings).mockResolvedValue([confirmed, rejected]);
    renderTask();
    expect(await screen.findByText("校验缺失")).toBeVisible();
    expect(api.getAgentFindings).toHaveBeenCalledWith("task", { include_rejected: true, skip: 0, limit: 200 });
    expect(screen.getByRole("meter", { name: "切片覆盖率" })).toHaveAttribute("aria-valuenow", "75");
    expect(screen.getByText("Prompt 缓存命中率 25%")).toBeVisible();
    expect(screen.getByLabelText("审计阶段").children).toHaveLength(6);
    await userEvent.click(screen.getByRole("button", { name: /Critic 已拦截误报.*1/ }));
    expect(screen.getByText("已有校验")).toBeVisible();
    expect(screen.getByText("0%")).toBeVisible();
    expect(screen.getByText("validator")).toBeVisible();
    vi.mocked(api.updateAgentFinding).mockResolvedValue(finding({ id: "fp", status: "false_positive" }));
    vi.mocked(api.getAgentFindings).mockResolvedValue([confirmed, { ...rejected, status: "false_positive" }]);
    await userEvent.click(screen.getByRole("button", { name: "标为误报" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "标为误报" })).toBeDisabled());
    expect(api.updateAgentFinding).toHaveBeenCalledWith("task", "fp", { status: "false_positive" });
    fireEvent.change(screen.getByRole("combobox", { name: "严重度" }), { target: { value: "low" } });
    expect(screen.getByText("当前筛选下没有发现")).toBeVisible();
  });

  it("links agents to slices and custom rules to recorded signal hits and findings", async () => {
    vi.mocked(api.getAgentSlices).mockResolvedValue([{
      id: "slice", task_id: "task", slice_key: "module", slice_type: "entrypoint_module", title: "校验模块",
      priority: "P0", target_files: ["src/input.ts"], entry_points: [], signal_ids: ["signal"], status: "skipped_budget",
      assigned_agent_id: "one", findings_count: 1, duration_ms: null,
    }]);
    vi.mocked(api.getAgentBlackboard).mockResolvedValue([{
      id: "note", task_id: "task", note_type: "custom_rule", note_key: "bounds", author_agent_id: "one",
      created_at: "2026-01-01T00:00:00Z", payload: { rule_id: "bounds" },
    }]);
    vi.mocked(api.getAgentSignals).mockResolvedValue([{
      id: "signal", task_id: "task", tool_name: "custom_rule", rule_id: "bounds", cwe_id: null, severity: "high",
      file_path: "src/input.ts", line_start: 1, line_end: 2, message: "输入范围", snippet: null,
      cluster_key: "input", triage_status: "confirmed", linked_finding_id: "finding",
    }]);
    renderTask();
    await userEvent.click(await screen.findByRole("button", { name: "校验模块" }));
    expect(screen.getByText("src/input.ts")).toBeVisible();
    expect(screen.getByText("预算不足，已跳过")).toBeVisible();
    await userEvent.click(screen.getByRole("tab", { name: "攻击面与安全黑板" }));
    expect(screen.getByText("1 条关联信号")).toBeVisible();
    await userEvent.click(screen.getByRole("tab", { name: "SAST 信号消化池" }));
    fireEvent.change(screen.getByLabelText("信号工具"), { target: { value: "bandit" } });
    expect(screen.getByText("当前筛选下没有信号")).toBeVisible();
    fireEvent.change(screen.getByLabelText("信号工具"), { target: { value: "custom_rule" } });
    await userEvent.click(screen.getByText("输入范围"));
    await userEvent.click(screen.getByRole("button", { name: "查看关联发现" }));
    expect(screen.getByText("校验缺失")).toBeVisible();
  });

  it("recovers missing sequences from history, resumes at the cursor, and applies the final snapshot", async () => {
    vi.mocked(api.getAgentTask).mockResolvedValueOnce(task({ status: "running", current_phase: "hunting", completed_at: null }))
      .mockResolvedValue(task());
    function recorded(sequence: number, message: string): api.AgentEvent {
      return { id: String(sequence), task_id: "task", event_type: "info", phase: null, sequence, message,
        tool_name: null, tool_duration_ms: null, finding_id: null, timestamp: "2026-01-01T00:00:00Z" };
    }
    vi.mocked(api.getAgentEvents).mockResolvedValueOnce([recorded(1, "历史开始")])
      .mockResolvedValueOnce([recorded(2, "补回中间记录"), recorded(3, "实时记录")]).mockResolvedValue([]);
    vi.mocked(api.streamAgentEvents).mockImplementation(async function* (_id, _after, _signal, onOpen) {
      onOpen?.();
      yield recorded(3, "实时记录");
      yield { sequence: 4, type: "task_end", status: "completed" };
    });
    renderTask();
    await userEvent.click(await screen.findByRole("tab", { name: "实时执行流" }));
    expect(await screen.findByText("补回中间记录")).toBeVisible();
    expect(screen.getAllByText("实时记录")).toHaveLength(1);
    expect(api.getAgentEvents).toHaveBeenCalledWith("task", { after_sequence: 1, limit: 500 });
    expect(api.streamAgentEvents).toHaveBeenCalledWith("task", 1, expect.any(AbortSignal), expect.any(Function));
    expect(await screen.findByText("历史回放")).toBeVisible();
  });
});
