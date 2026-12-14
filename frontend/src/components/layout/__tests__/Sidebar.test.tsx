import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { routeMetadata } from "@/app/navigation";
import { AdminRoute } from "@/app/AdminRoute";
import i18n from "@/i18n";
import Sidebar from "../Sidebar";

const auth = { isAdmin: true, isLoading: false };
vi.mock("@/shared/context/AuthContext", () => ({ useAuth: () => auth }));
beforeEach(() => { auth.isAdmin = true; auth.isLoading = false; });

it("keeps personal settings visible but hides user management for members", () => {
  auth.isAdmin = false;
  const nav = within(renderSidebar(false));
  expect(nav.queryByRole("link", { name: i18n.t("common:userManagement") })).toBeNull();
  expect(nav.getByRole("link", { name: i18n.t("common:personalSettings") })).toHaveAttribute("href", "/settings");
  expect(routeMetadata.filter(route => route.adminOnly).map(route => route.path)).toEqual(["/admin"]);
});

it.each([true, false])("waits for the profile and guards a direct /admin visit with admin=%s", async isAdmin => {
  auth.isAdmin = isAdmin;
  auth.isLoading = true;
  const view = () => <MemoryRouter initialEntries={["/admin"]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <Routes>
      <Route path="/admin" element={<AdminRoute><div>admin page</div></AdminRoute>} />
      <Route path="/settings" element={<div>settings page</div>} />
    </Routes>
  </MemoryRouter>;
  const { rerender } = render(view());
  expect(screen.getByRole("status")).toBeVisible();
  expect(screen.queryByText("admin page")).toBeNull();
  auth.isLoading = false;
  rerender(view());
  expect(await screen.findByText(isAdmin ? "admin page" : "settings page")).toBeVisible();
  expect(screen.queryByText(isAdmin ? "settings page" : "admin page")).toBeNull();
});

function renderSidebar(collapsed: boolean) {
  render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Sidebar collapsed={collapsed} setCollapsed={vi.fn()} />
    </MemoryRouter>,
  );
  return screen.getByRole("navigation");
}

it("lets the navigation shrink and scroll vertically", () => {
  expect(renderSidebar(false)).toHaveClass(
    "flex-1", "min-h-0", "overflow-y-auto", "overflow-x-hidden", "custom-scrollbar",
  );
});

it.each(["expanded", "collapsed"])("renders every visible route when %s", mode => {
  const collapsed = mode === "collapsed";
  const nav = within(renderSidebar(collapsed));
  const visibleRoutes = routeMetadata.filter(route => route.visible);
  expect(nav.getAllByRole("link")).toHaveLength(visibleRoutes.length);

  for (const { path, titleKey } of visibleRoutes) {
    const label = i18n.t(titleKey);
    const link = nav.getByRole("link", { name: label });
    expect(link).toHaveAttribute("href", path);
    if (collapsed) {
      expect(link).toHaveAttribute("title", label);
      expect(link.querySelector("svg")).toBeVisible();
    } else {
      expect(within(link).getByText(label)).toBeVisible();
    }
  }
});
