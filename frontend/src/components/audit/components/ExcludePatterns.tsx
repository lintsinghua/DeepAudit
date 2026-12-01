import { useTranslation } from "react-i18next";
import i18n from "@/i18n";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Badge } from "@/components/ui/badge";

export const COMMON_EXCLUDE_PATTERNS = [
  {
    label: "node_modules",
    value: "node_modules/**",
    get description() { return i18n.t("audit:nodeJsDependencies"); },
  },
  { label: ".git", value: ".git/**", get description() { return i18n.t("audit:gitMetadata"); } },
  { label: "dist/build", value: "dist/**", get description() { return i18n.t("audit:buildOutput"); } },
  { label: "logs", value: "*.log", get description() { return i18n.t("audit:logFiles"); } },
  { label: "cache", value: ".cache/**", get description() { return i18n.t("audit:cacheFiles"); } },
  { label: "temp", value: "temp/**", get description() { return i18n.t("audit:temporaryFiles"); } },
  { label: "vendor", value: "vendor/**", get description() { return i18n.t("audit:thirdPartyLibraries"); } },
  { label: "coverage", value: "coverage/**", get description() { return i18n.t("audit:testCoverageReports"); } },
];

interface ExcludePatternsProps {
  patterns: string[];
  onToggle: (pattern: string) => void;
  onAdd: (pattern: string) => void;
  onRemove: (pattern: string) => void;
}

export default function ExcludePatterns({
  patterns,
  onToggle,
  onAdd,
  onRemove,
}: ExcludePatternsProps) {
  const { t: translate } = useTranslation();
  return (
    <div className="space-y-4">
      <div>
        <Label className="text-base font-bold uppercase">{translate("audit:exclusionPatterns")}</Label>
        <p className="text-sm text-muted-foreground mt-1 font-bold">
          {translate("audit:chooseFileAndDirectoryPatternsToExcludeFromThe")}
        </p>
      </div>

      {/* 常用排除模式 */}
      <div className="grid grid-cols-2 gap-3">
        {COMMON_EXCLUDE_PATTERNS.map((pattern) => (
          <div
            key={pattern.value}
            className="flex items-center space-x-3 p-3 border-2 border-border bg-background hover:bg-background transition-all"
          >
            <Checkbox
              checked={patterns.includes(pattern.value)}
              onCheckedChange={() => onToggle(pattern.value)}
              className="rounded-none border-2 border-border data-[state=checked]:bg-primary data-[state=checked]:text-foreground"
            />
            <div className="flex-1">
              <p className="text-sm font-bold uppercase">{pattern.label}</p>
              <p className="text-xs text-muted-foreground font-bold">
                {pattern.description}
              </p>
            </div>
          </div>
        ))}
      </div>

      {/* 自定义排除模式 */}
      <CustomPatternInput onAdd={onAdd} />

      {/* 已选择的排除模式 */}
      {patterns.length > 0 && (
        <SelectedPatterns patterns={patterns} onRemove={onRemove} />
      )}
    </div>
  );
}

function CustomPatternInput({ onAdd }: { onAdd: (pattern: string) => void }) {
  const { t: translate } = useTranslation();
  const handleAdd = (input: HTMLInputElement) => {
    if (input.value.trim()) {
      onAdd(input.value);
      input.value = "";
    }
  };

  return (
    <div className="space-y-2">
      <Label className="font-bold uppercase">{translate("audit:customExclusionPattern")}</Label>
      <div className="flex space-x-2">
        <Input
          placeholder={translate("audit:exampleTmpTest")}
          onKeyPress={(e) => {
            if (e.key === "Enter") {
              handleAdd(e.currentTarget);
            }
          }}
          className="retro-input h-10"
        />
        <Button
          type="button"
          variant="outline"
          onClick={(e) => {
            const input = e.currentTarget
              .previousElementSibling as HTMLInputElement;
            handleAdd(input);
          }}
          className="retro-btn bg-background text-foreground h-10"
        >
          {translate("common:add")}
        </Button>
      </div>
    </div>
  );
}

function SelectedPatterns({
  patterns,
  onRemove,
}: {
  patterns: string[];
  onRemove: (pattern: string) => void;
}) {
  const { t: translate } = useTranslation();
  return (
    <div className="space-y-2">
      <Label className="font-bold uppercase">{translate("audit:selectedExclusionPatterns")}</Label>
      <div className="flex flex-wrap gap-2">
        {patterns.map((pattern) => (
          <Badge
            key={pattern}
            variant="secondary"
            className="cursor-pointer hover:bg-red-100 hover:text-red-800 rounded-none border-2 border-border bg-muted text-foreground font-mono font-bold"
            onClick={() => onRemove(pattern)}
          >
            {pattern} ×
          </Badge>
        ))}
      </div>
    </div>
  );
}
