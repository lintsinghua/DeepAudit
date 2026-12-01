import { cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { apiClient } from "@/shared/api/serverClient";
import Dashboard from "../Dashboard";

vi.mock("recharts", async importOriginal => ({
  ...await importOriginal<typeof import("recharts")>(),
  ResponsiveContainer: ({ children }: { children: ReactNode }) => children,
  PieChart: ({ children }: { children: ReactNode }) => children,
  Pie: ({ data }: { data: { name: string; value: number }[] }) =>
    data.map(item => <span key={item.name}>{item.name} ({item.value})</span>),
  Tooltip: () => null,
}));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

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
  const get = vi.spyOn(apiClient, "get").mockImplementation(async url => ({ data: await responses[url] }));
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Dashboard /></MemoryRouter>);
  expect(await screen.findByText("41")).toBeVisible();
  finishDistribution({ issues_by_type: { bug: 3, custom: 1 } });
  expect(await screen.findByText("潜在Bug (3)")).toBeVisible();
  expect(screen.getByText("custom (1)")).toBeVisible();
  finishRules({ items: [{ rules_count: 5, enabled_rules_count: 2 }] });
  expect(await screen.findByText("2/5")).toBeVisible();
  expect(get.mock.calls.map(([url]) => url).sort()).toEqual(Object.keys(responses).sort());
});
