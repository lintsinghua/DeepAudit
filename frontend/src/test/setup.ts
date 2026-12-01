/// <reference types="vitest/jsdom" />
import "@testing-library/jest-dom/vitest";
import { vi } from "vitest";

// Radix UI pointer capture & scrollIntoView polyfills for JSDOM
if (typeof Element !== "undefined") {
  if (!Element.prototype.hasPointerCapture) Element.prototype.hasPointerCapture = () => false;
  if (!Element.prototype.setPointerCapture) Element.prototype.setPointerCapture = () => {};
  if (!Element.prototype.releasePointerCapture) Element.prototype.releasePointerCapture = () => {};
  if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {};
}
if (typeof ResizeObserver === "undefined") {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
}

// Use the simulated browser's storage even on Node versions that expose their own.
vi.stubGlobal("localStorage", jsdom.window.localStorage);
localStorage.setItem("deepaudit_ui_lang", "zh");
const { default: i18n } = await import("@/i18n");
await i18n.changeLanguage("zh");
