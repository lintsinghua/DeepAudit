import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  FONT_PREFERENCE_ATTRIBUTE,
  FONT_PREFERENCE_STORAGE_KEY,
  applyFontPreference,
  getStoredFontPreference,
  normalizeFontPreference,
  setFontPreference,
} from "../fontPreference";

describe("fontPreference helpers", () => {
  beforeEach(() => {
    localStorage.removeItem(FONT_PREFERENCE_STORAGE_KEY);
    document.documentElement.removeAttribute(FONT_PREFERENCE_ATTRIBUTE);
  });

  it("defaults to the cyber pixel font when nothing is stored", () => {
    expect(getStoredFontPreference()).toBe("pixel");
  });

  it("normalizes unknown or missing values to pixel", () => {
    expect(normalizeFontPreference("comic-sans")).toBe("pixel");
    expect(normalizeFontPreference(null)).toBe("pixel");
    expect(normalizeFontPreference(undefined)).toBe("pixel");
    expect(normalizeFontPreference("system")).toBe("system");
  });

  it("applies the system font as a data attribute on the document root", () => {
    applyFontPreference("system");
    expect(document.documentElement.getAttribute(FONT_PREFERENCE_ATTRIBUTE)).toBe("system");
    applyFontPreference("pixel");
    expect(document.documentElement.hasAttribute(FONT_PREFERENCE_ATTRIBUTE)).toBe(false);
  });

  it("persists the selection and applies it immediately", () => {
    setFontPreference("system");
    expect(localStorage.getItem(FONT_PREFERENCE_STORAGE_KEY)).toBe("system");
    expect(getStoredFontPreference()).toBe("system");
    expect(document.documentElement.getAttribute(FONT_PREFERENCE_ATTRIBUTE)).toBe("system");

    setFontPreference("pixel");
    expect(localStorage.getItem(FONT_PREFERENCE_STORAGE_KEY)).toBe("pixel");
    expect(getStoredFontPreference()).toBe("pixel");
    expect(document.documentElement.hasAttribute(FONT_PREFERENCE_ATTRIBUTE)).toBe(false);
  });

  it("falls back to pixel when localStorage cannot be read", () => {
    localStorage.setItem(FONT_PREFERENCE_STORAGE_KEY, "system");
    const spy = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("storage unavailable");
    });
    try {
      expect(getStoredFontPreference()).toBe("pixel");
    } finally {
      spy.mockRestore();
    }
  });
});
