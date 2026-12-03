import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { routeMetadata } from "@/app/navigation";
import i18n from "@/i18n";
import Sidebar from "../Sidebar";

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
