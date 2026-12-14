import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import i18n from "@/i18n";
import { apiClient } from "@/shared/api/serverClient";
import AuditRules from "../AuditRules";
import PromptManager from "../PromptManager";

const auth = { isAdmin: false, user: { is_superuser: true } };
vi.mock("@/shared/context/AuthContext", () => ({ useAuth: () => auth }));

beforeEach(async () => { await i18n.changeLanguage("en"); });
afterEach(() => vi.restoreAllMocks());

it.each([true, false])("uses isAdmin=%s to protect system rule switches", async isAdmin => {
  auth.isAdmin = isAdmin;
  auth.user.is_superuser = !isAdmin;
  const ruleSet = {
    id: "set", name: "Shared rules", is_active: true, is_system: true, rules_count: 1, enabled_rules_count: 1,
    rules: [{ id: "rule", rule_code: "R1", category: "security", name: "Example rule", severity: "medium", enabled: true }],
  };
  vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [ruleSet], total: 1 } });
  render(<AuditRules />);
  await userEvent.click(await screen.findByText("Shared rules"));
  const toggle = screen.getByRole("switch", { name: "Example rule" });
  if (isAdmin) expect(toggle).toBeEnabled();
  else expect(toggle).toBeDisabled();
});

it.each([true, false])("restricts changing system template status and defaults (admin=%s)", async isAdmin => {
  auth.isAdmin = isAdmin;
  auth.user.is_superuser = !isAdmin;
  const template = { id: "template", name: "Baseline", is_active: true, is_system: true, template_type: "system" };
  vi.spyOn(apiClient, "get").mockResolvedValue({ data: { items: [template], total: 1 } });
  const put = vi.spyOn(apiClient, "put").mockResolvedValue({ data: template });
  const post = vi.spyOn(apiClient, "post").mockResolvedValue({ data: {} });
  render(<PromptManager />);
  await screen.findByText("Baseline");
  if (isAdmin) {
    await userEvent.click(screen.getByRole("switch", { name: /Enable template/ }));
    expect(put).toHaveBeenCalledWith("/prompts/template", { is_active: false });
    await userEvent.click(await screen.findByRole("button", { name: "Set as default" }));
    expect(post).toHaveBeenCalledWith("/prompts/template/set-default");
  } else {
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.queryByRole("button", { name: "Set as default" })).toBeNull();
  }
});
