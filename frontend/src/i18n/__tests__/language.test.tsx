import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import i18n, { resources } from "@/i18n";
import PageMeta, { AppWrapper } from "@/components/layout/PageMeta";
import { LanguageToggle } from "@/components/ui/language-toggle";
import { severityLabels } from "@/pages/AgentAudit/workbench";

afterEach(async () => { await act(() => i18n.changeLanguage("zh")); });

it("normalizes regional languages and updates live controls, metadata and utility labels", async () => {
  await i18n.changeLanguage("zh-TW");
  render(<AppWrapper><LanguageToggle /><PageMeta titleKey="common:projects" /></AppWrapper>);
  const user = userEvent.setup();
  expect(document.documentElement.lang).toBe("zh-CN");
  expect(severityLabels.critical).toBe("严重");
  await user.click(screen.getByRole("button", { name: "EN" }));
  expect(document.documentElement.lang).toBe("en");
  expect(localStorage.getItem("deepaudit_ui_lang")).toBe("en");
  expect(screen.getByRole("button", { name: "EN" })).toHaveAttribute("aria-pressed", "true");
  await waitFor(() => expect(document.title).toBe("Projects - DeepAudit"));
  expect(severityLabels.critical).toBe("Critical");
  await user.click(screen.getByRole("button", { name: "中文" }));
  await waitFor(() => expect(document.title).toBe("项目管理 - DeepAudit"));
  await act(() => i18n.changeLanguage("en-GB"));
  expect(i18n.resolvedLanguage).toBe("en");
});

it("has the same nonempty keys in every namespace", () => {
  expect(Object.keys(resources.en).sort()).toEqual(Object.keys(resources.zh).sort());
  for (const ns of Object.keys(resources.zh) as (keyof typeof resources.zh)[]) {
    expect(Object.keys(resources.en[ns]).sort()).toEqual(Object.keys(resources.zh[ns]).sort());
    for (const value of [...Object.values(resources.en[ns]), ...Object.values(resources.zh[ns])]) {
      expect(value.trim()).not.toBe("");
    }
  }
});
