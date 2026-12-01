import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { cloneElement, type ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { apiClient } from "@/shared/api/serverClient";
import Dashboard from "../Dashboard";

// JSDOM has no layout. Give the real charts a measured width for SVG and hover events.
vi.mock("recharts", async importOriginal => ({
  ...await importOriginal<typeof import("recharts")>(),
  ResponsiveContainer: ({ children, height }: { children: ReactElement<{ width: number; height: number }>; height: number }) =>
    cloneElement(children, { width: 480, height }),
}));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

function renderDashboard(responses: Record<string, unknown>) {
  const data: Record<string, unknown> = {
    "/projects/stats": {
      total_projects: 0, active_projects: 0, total_tasks: 0, completed_tasks: 0,
      total_issues: 0, resolved_issues: 0, avg_quality_score: 0,
    },
    "/tasks/stats": { issues_by_type: {} },
    "/rules": { items: [] },
    "/prompts": { items: [] },
    "/projects/": [],
    "/tasks/": [],
    "/agent-tasks/": [],
    ...responses,
  };
  const get = vi.spyOn(apiClient, "get").mockImplementation(async url => ({ data: await data[url] }));
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Dashboard /></MemoryRouter>);
  return get;
}

it("renders the overview and aggregated distribution independently of rule statistics", async () => {
  let finishDistribution!: (value: { issues_by_type: Record<string, number> }) => void;
  let finishRules!: (value: { items: { rules_count: number; enabled_rules_count: number }[] }) => void;
  const responses: Record<string, unknown> = {
    "/projects/stats": { total_projects: 41, total_issues: 4, resolved_issues: 1 },
    "/tasks/stats": new Promise(resolve => { finishDistribution = resolve; }),
    "/rules": new Promise(resolve => { finishRules = resolve; }),
    "/prompts": { items: [] },
    "/projects/": [],
    "/tasks/": ["one", "two"].map(id => ({ id, status: "pending", created_at: "2026-01-01", quality_score: 0 })),
    "/agent-tasks/": [],
  };
  const get = renderDashboard(responses);
  expect(await screen.findByText("41")).toBeVisible();
  finishDistribution({ issues_by_type: { bug: 3, custom: 1 } });
  const legend = await screen.findByRole("list", { name: "问题类型分布" });
  const rows = within(legend).getAllByRole("listitem");
  expect(rows).toHaveLength(2);
  expect(within(rows[0]).getByText("潜在Bug")).toBeVisible();
  expect(within(rows[0]).getByText("3 (75%)")).toBeVisible();
  expect(within(rows[1]).getByText("custom")).toBeVisible();
  expect(within(rows[1]).getByText("1 (25%)")).toBeVisible();
  const slices = await screen.findAllByRole("img");
  expect(slices).toHaveLength(2);
  expect(slices[0]).toHaveAttribute("stroke-width", "2");
  finishRules({ items: [{ rules_count: 5, enabled_rules_count: 2 }] });
  expect(await screen.findByText("2/5")).toBeVisible();
  expect(get.mock.calls.map(([url]) => url).sort()).toEqual(Object.keys(responses).sort());
});

it("shows a single category in the legend and tooltip with a seamless, unlabeled donut", async () => {
  renderDashboard({ "/tasks/stats": { issues_by_type: { security: 42, bug: 0 } } });
  const legend = await screen.findByRole("list", { name: "问题类型分布" });
  const row = within(legend).getByRole("listitem");
  expect(within(row).getByText("安全问题")).toBeVisible();
  expect(within(row).getByText("42 (100%)")).toBeVisible();
  expect(row.querySelector('[aria-hidden="true"]')).toHaveStyle({ backgroundColor: "#f43f5e" });

  await waitFor(() => {
    const slice = screen.getByRole("img");
    expect(slice).toHaveAttribute("stroke", "none");
    expect(slice).toHaveAttribute("stroke-width", "0");
    expect(slice.getAttribute("d")).toContain("A 44,44");
    const svg = slice.closest("svg");
    expect(svg).not.toBeNull();
    expect(svg!.querySelector("text")).toBeNull();
  });
  fireEvent.mouseEnter(screen.getByRole("img"));
  const tooltip = await screen.findByRole("tooltip");
  expect(tooltip).toHaveClass("bg-popover", "text-popover-foreground");
  expect(tooltip).toHaveTextContent(/^安全问题42 \(100%\)$/);
  expect(tooltip.querySelector('[aria-hidden="true"]')).toHaveStyle({ backgroundColor: "#f43f5e" });
});

it("distinguishes tasks finished in the same minute and keeps the full timestamp in the quality tooltip", async () => {
  const completedAt = "2026-01-06T09:15:04";
  renderDashboard({
    "/tasks/": [95.54, 100].map((score, index) => ({
      id: String(index), status: "completed", created_at: completedAt, completed_at: completedAt, quality_score: score,
    })),
  });
  const day = new Date(completedAt).toLocaleDateString("zh-CN", { month: "short", day: "numeric" });
  const secondTick = await screen.findByText(`${day} #2`);
  expect(screen.getByText(day)).toBeVisible();
  const chart = secondTick.closest(".recharts-wrapper")!;
  const tick = secondTick.closest("text")!;
  fireEvent.mouseMove(chart, { clientX: Number(tick.getAttribute("x")), clientY: 40 });
  const tooltip = await screen.findByRole("tooltip");
  expect(tooltip).toHaveClass("bg-popover", "text-popover-foreground");
  expect(within(tooltip).getByText(new Date(completedAt).toLocaleString("zh-CN"))).toBeVisible();
  expect(tooltip).toHaveTextContent("质量分: 100.0");
});
