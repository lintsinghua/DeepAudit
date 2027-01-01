/**
 * Appearance Settings Component
 * Cyberpunk Terminal Aesthetic
 */

import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Type } from "lucide-react";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  getStoredFontPreference,
  normalizeFontPreference,
  setFontPreference,
  type FontPreference,
} from "@/shared/utils/fontPreference";

const fontOptions: { value: FontPreference; labelKey: string; descriptionKey: string }[] = [
  {
    value: "pixel",
    labelKey: "system:fontPixelOption",
    descriptionKey: "system:fontPixelOptionDescription",
  },
  {
    value: "system",
    labelKey: "system:fontSystemOption",
    descriptionKey: "system:fontSystemOptionDescription",
  },
];

export function AppearanceSettings() {
  const { t: translate } = useTranslation();
  const [preference, setPreference] = useState<FontPreference>(() => getStoredFontPreference());
  const name = useId();

  function chooseFont(value: string) {
    const next = normalizeFontPreference(value);
    setPreference(next);
    setFontPreference(next);
  }

  return (
    <div className="cyber-card p-6 space-y-4">
      <div className="flex items-center gap-2">
        <Type className="w-4 h-4 text-primary" />
        <h2 className="text-base font-bold uppercase tracking-wider text-foreground">
          {translate("system:displayFont")}
        </h2>
      </div>
      <p className="text-xs text-muted-foreground">{translate("system:displayFontDescription")}</p>
      <RadioGroup
        name={name}
        value={preference}
        onValueChange={chooseFont}
        aria-label={translate("system:displayFont")}
        className="gap-3"
      >
        {fontOptions.map(option => {
          const optionId = `${name}-${option.value}`;
          return (
            <div key={option.value} className="flex items-start gap-3 rounded-lg border border-border p-3">
              <RadioGroupItem id={optionId} value={option.value} className="mt-0.5" />
              <div className="space-y-1">
                <Label htmlFor={optionId} className="cursor-pointer text-sm font-bold text-foreground">
                  {translate(option.labelKey)}
                </Label>
                <p className="text-xs text-muted-foreground">{translate(option.descriptionKey)}</p>
              </div>
            </div>
          );
        })}
      </RadioGroup>
    </div>
  );
}

export default AppearanceSettings;
