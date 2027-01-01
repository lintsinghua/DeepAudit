/**
 * Interface font preference helpers.
 *
 * Users can switch the interface between DeepAudit's default cyber pixel font
 * (ArkPixel) and the operating system's default UI font. The choice is stored
 * per browser and reflected on <html data-font="system"> so CSS can react to it.
 */

export type FontPreference = "pixel" | "system";

export const FONT_PREFERENCE_STORAGE_KEY = "deepaudit_font_preference";
export const FONT_PREFERENCE_ATTRIBUTE = "data-font";
const SYSTEM_FONT_VALUE = "system";

export function normalizeFontPreference(value: unknown): FontPreference {
  return value === SYSTEM_FONT_VALUE ? "system" : "pixel";
}

export function getStoredFontPreference(): FontPreference {
  try {
    return normalizeFontPreference(window.localStorage.getItem(FONT_PREFERENCE_STORAGE_KEY));
  } catch {
    return "pixel";
  }
}

export function applyFontPreference(preference: FontPreference): void {
  const root = document.documentElement;
  if (normalizeFontPreference(preference) === SYSTEM_FONT_VALUE) {
    root.setAttribute(FONT_PREFERENCE_ATTRIBUTE, SYSTEM_FONT_VALUE);
  } else {
    root.removeAttribute(FONT_PREFERENCE_ATTRIBUTE);
  }
}

export function setFontPreference(preference: FontPreference): void {
  const normalized = normalizeFontPreference(preference);
  try {
    window.localStorage.setItem(FONT_PREFERENCE_STORAGE_KEY, normalized);
  } catch {
    // Storage can be unavailable (private mode, quota); still apply for this page.
  }
  applyFontPreference(normalized);
}
