import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { api } from "@/shared/config/database";
import CreateAgentTaskDialog from "@/components/agent/CreateAgentTaskDialog";

vi.mock("@/shared/config/database", () => ({ api: { getProjects: vi.fn(), getProjectBranches: vi.fn() } }));
afterEach(cleanup);

describe("v2 task configuration", () => {
  it("uses project branch defaults and preserves validated scope, profile and budget values", async () => {
    vi.mocked(api.getProjects).mockResolvedValue([{
      id: "project", name: "Example", source_type: "repository", default_branch: "main", owner_id: "owner",
      repository_url: "https://example.test/project", programming_languages: "TypeScript", is_active: true, created_at: "", updated_at: "",
    }]);
    vi.mocked(api.getProjectBranches).mockResolvedValue({ branches: ["release"], default_branch: "release" });
    const save = vi.fn().mockResolvedValue({ id: "static-task" });
    render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <CreateAgentTaskDialog open onOpenChange={vi.fn()} createStaticTask={save} />
    </MemoryRouter>);
    const user = userEvent.setup();
    expect(await screen.findByRole("radio", { name: /标准引擎/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: "平衡整仓" })).toBeChecked();
    expect(screen.getByLabelText("最大并发数")).toHaveValue(4);
    const budget = screen.getByLabelText("Token 预算");
    expect(budget).toHaveValue(15000000);
    expect(budget).toHaveAttribute("min", "0");
    expect(screen.getByLabelText("最大并发数")).toHaveAttribute("min", "1");
    expect(screen.getByLabelText("超时（秒）")).toHaveAttribute("min", "1");
    await user.click(screen.getByRole("radio", { name: /深度全量切片/ }));
    expect(budget).toHaveValue(30000000);
    await screen.findByRole("option", { name: "Example" });
    await user.selectOptions(screen.getByLabelText("项目"), "project");
    await screen.findByText("release");
    await user.click(screen.getByRole("radio", { name: /CodeQL/ }));
    expect(screen.getByRole("link", { name: /许可条款/ })).toBeVisible();
    await user.click(screen.getByRole("radio", { name: "快速高危优先" }));
    expect(budget).toHaveValue(5000000);
    fireEvent.change(budget, { target: { value: "0" } });
    expect(budget).toBeValid();
    await user.click(screen.getByText("任务信息与审计范围"));
    fireEvent.change(screen.getByLabelText("目标文件（每行一路径）"), { target: { value: "src/a,b.ts\nsrc/b.ts\nsrc/b.ts" } });
    fireEvent.change(screen.getByLabelText("目标漏洞类型（每行一项）"), { target: { value: "weak_crypto" } });
    await user.click(screen.getByRole("button", { name: "创建并启动审计" }));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save.mock.calls[0][0]).toEqual({
      project_id: "project", name: "Example 白盒审计", description: undefined, branch_name: "release",
      engine_mode: "deep_codeql", audit_profile: "quick", max_concurrency: 4, token_budget: 0, timeout_seconds: 1800,
      target_files: ["src/a,b.ts", "src/b.ts"], target_vulnerabilities: ["weak_crypto"],
      exclude_patterns: ["node_modules/**", ".git/**", "dist/**", "build/**", "*.log"],
    });
  });
});
