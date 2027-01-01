import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, it } from "vitest";
import i18n from "@/i18n";
import { AppearanceSettings } from "../AppearanceSettings";
import {
  FONT_PREFERENCE_ATTRIBUTE,
  FONT_PREFERENCE_STORAGE_KEY,
} from "@/shared/utils/fontPreference";

beforeEach(async () => {
  await i18n.changeLanguage("en-US");
  localStorage.removeItem(FONT_PREFERENCE_STORAGE_KEY);
  document.documentElement.removeAttribute(FONT_PREFERENCE_ATTRIBUTE);
});

afterEach(async () => {
  localStorage.removeItem(FONT_PREFERENCE_STORAGE_KEY);
  document.documentElement.removeAttribute(FONT_PREFERENCE_ATTRIBUTE);
  await act(() => i18n.changeLanguage("zh"));
});

it("defaults to the cyber pixel font and switches to the system font with persistence", async () => {
  render(<AppearanceSettings />);
  const user = userEvent.setup();

  const pixel = screen.getByRole("radio", { name: /Cyber pixel font/i });
  const system = screen.getByRole("radio", { name: /System default font/i });
  expect(pixel).toBeChecked();
  expect(system).not.toBeChecked();
  expect(document.documentElement.hasAttribute(FONT_PREFERENCE_ATTRIBUTE)).toBe(false);

  await user.click(system);
  expect(system).toBeChecked();
  expect(document.documentElement.getAttribute(FONT_PREFERENCE_ATTRIBUTE)).toBe("system");
  expect(localStorage.getItem(FONT_PREFERENCE_STORAGE_KEY)).toBe("system");

  await user.click(pixel);
  expect(pixel).toBeChecked();
  expect(document.documentElement.hasAttribute(FONT_PREFERENCE_ATTRIBUTE)).toBe(false);
  expect(localStorage.getItem(FONT_PREFERENCE_STORAGE_KEY)).toBe("pixel");
});

it("restores the previously stored system font selection", () => {
  localStorage.setItem(FONT_PREFERENCE_STORAGE_KEY, "system");
  render(<AppearanceSettings />);
  expect(screen.getByRole("radio", { name: /System default font/i })).toBeChecked();
});
