import { afterEach, expect, it, vi } from "vitest";
import { api } from "../database";
import { apiClient } from "../serverClient";

afterEach(() => vi.restoreAllMocks());

it("passes admin scope to both project lists and stats", async () => {
  const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: [] });
  await api.getProjects({ scope: "mine" });
  expect(get).toHaveBeenLastCalledWith("/projects/", { params: { scope: "mine" } });
  await api.getProjectStats("all");
  expect(get).toHaveBeenLastCalledWith("/projects/stats", { params: { scope: "all" } });
});

it("keeps the array API and uses the page length when a response has no count header", async () => {
  const items = [{ id: "late-project" }];
  const get = vi.spyOn(apiClient, "get").mockResolvedValue({ data: items });
  expect(await api.getProjects()).toBe(items);
  expect(get).toHaveBeenCalledWith("/projects/");
  const params = { skip: 100, limit: 5, search: "import", source_type: "repository" };
  expect(await api.getProjects(params)).toBe(items);
  expect(get).toHaveBeenLastCalledWith("/projects/", { params });
  expect(await api.getProjectsPage(params)).toEqual({ items, total: 1 });
});

it("collects all project selector options in batches of 500 using the filtered total", async () => {
  const first = Array.from({ length: 500 }, (_, i) => ({ id: String(i) }));
  const last = [{ id: "project-501" }];
  const headers = { "x-total-count": "501" };
  const get = vi.spyOn(apiClient, "get")
    .mockResolvedValueOnce({ data: first, headers })
    .mockResolvedValueOnce({ data: last, headers });
  const filters = { search: "release", source_type: "zip" };
  expect(await api.getAllProjects(filters)).toEqual([...first, ...last]);
  expect(get.mock.calls).toEqual([
    ["/projects/", { params: { ...filters, skip: 0, limit: 500 } }],
    ["/projects/", { params: { ...filters, skip: 500, limit: 500 } }],
  ]);
});
