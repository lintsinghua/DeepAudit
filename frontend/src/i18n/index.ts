import i18n from "i18next";
import LanguageDetector from "i18next-browser-languagedetector";
import { initReactI18next } from "react-i18next";
import zh from "./locales/zh";
import en from "./locales/en";

export const resources = { zh, en };

export function uiLocale() {
  return i18n.resolvedLanguage === "en" ? "en-US" : "zh-CN";
}

function syncDocumentLanguage() {
  if (typeof document !== "undefined") {
    document.documentElement.lang = i18n.resolvedLanguage === "en" ? "en" : "zh-CN";
  }
}

i18n.on("languageChanged", syncDocumentLanguage);
void i18n.use(LanguageDetector).use(initReactI18next).init({
  resources,
  supportedLngs: ["zh", "en"],
  load: "languageOnly",
  fallbackLng: "zh",
  defaultNS: "common",
  ns: Object.keys(zh),
  initImmediate: false,
  detection: {
    order: ["localStorage", "navigator"],
    lookupLocalStorage: "deepaudit_ui_lang",
    caches: ["localStorage"],
  },
  interpolation: { escapeValue: false },
}, syncDocumentLanguage);

export default i18n;
