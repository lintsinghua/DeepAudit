import { useTranslation } from "react-i18next";
import { Languages } from "lucide-react";
import { cn } from "@/shared/utils/utils";

export function LanguageToggle({ compact = false }: { compact?: boolean }) {
  const { i18n, t } = useTranslation();
  const active = i18n.resolvedLanguage === "en" ? "en" : "zh";
  const next = active === "zh" ? "en" : "zh";
  const labels = { zh: i18n.getFixedT("zh")("common:chinese"), en: "EN" };
  const button = "inline-flex items-center justify-center whitespace-nowrap rounded-md px-2 py-1.5 font-mono text-xs leading-4 transition-all duration-200 motion-reduce:transition-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary";

  if (compact) return (
    <button
      type="button"
      className={cn(
        button,
        "gap-1 dark:cyber-bg-elevated dark:border dark:border-[#1a2535] bg-muted border border-border text-muted-foreground hover:text-primary hover:border-primary/30"
      )}
      onClick={() => void i18n.changeLanguage(next)}
      aria-label={t("common:switchLanguage")}
      title={t("common:switchLanguage")}
    >
      <Languages aria-hidden="true" size={14} />
      <span lang={next}>{labels[next]}</span>
    </button>
  );

  return (
    <div
      role="group"
      aria-label={t("common:interfaceLanguage")}
      className="inline-flex shrink-0 items-center gap-1 p-1 rounded-lg dark:cyber-bg-elevated dark:border dark:border-[#1a2535] bg-muted border border-border"
    >
      {(["zh", "en"] as const).map(language => {
        const isActive = active === language;
        return (
          <button
            key={language}
            type="button"
            lang={language}
            aria-pressed={isActive}
            onClick={() => void i18n.changeLanguage(language)}
            className={cn(
              button,
              isActive
                ? "dark:bg-primary/20 dark:text-primary dark:border dark:border-primary/40 bg-white text-primary border border-primary/30 shadow-sm"
                : "border border-transparent text-muted-foreground hover:text-foreground dark:hover:bg-white/5 hover:bg-white/50"
            )}
          >
            {labels[language]}
          </button>
        );
      })}
    </div>
  );
}
