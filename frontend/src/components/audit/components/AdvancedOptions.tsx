import { useTranslation } from "react-i18next";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { AlertCircle } from "lucide-react";
import type { CreateAuditTaskForm } from "@/shared/types";

interface AdvancedOptionsProps {
  scanConfig: CreateAuditTaskForm["scan_config"];
  onUpdate: (updates: Partial<CreateAuditTaskForm["scan_config"]>) => void;
  onOpenFileSelection: () => void;
}

export default function AdvancedOptions({
  scanConfig,
  onUpdate,
  onOpenFileSelection,
}: AdvancedOptionsProps) {
  const { t: translate } = useTranslation();
  const hasSelectedFiles =
    scanConfig.file_paths && scanConfig.file_paths.length > 0;

  return (
    <div className="space-y-6">
      <div>
        <Label className="text-base font-bold uppercase">{translate("audit:scanSettings")}</Label>
        <p className="text-sm text-muted-foreground mt-1 font-bold">
          {translate("audit:configureTheCodeScan")}
        </p>
      </div>

      <div className="grid grid-cols-2 gap-6">
        {/* 左侧：复选框选项 */}
        <div className="space-y-4">
          <CheckboxOption
            checked={scanConfig.include_tests}
            onChange={(checked) => onUpdate({ include_tests: checked })}
            label={translate("audit:includeTestFiles")}
            description={translate("audit:scanFilesMatchingTestSpecAndSimilarPatterns")}
          />
          <CheckboxOption
            checked={scanConfig.include_docs}
            onChange={(checked) => onUpdate({ include_docs: checked })}
            label={translate("audit:includeDocumentation")}
            description={translate("audit:scanReadmeFilesAndDocumentationDirectories")}
          />
        </div>

        {/* 右侧：输入选项 */}
        <div className="space-y-4">
          <div className="space-y-2">
            <Label htmlFor="max_file_size" className="font-bold uppercase">
              {translate("audit:maximumFileSizeKb")}
            </Label>
            <Input
              id="max_file_size"
              type="number"
              value={scanConfig.max_file_size}
              onChange={(e) =>
                onUpdate({ max_file_size: parseInt(e.target.value) || 200 })
              }
              min="1"
              max="10240"
              className="retro-input h-10"
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="analysis_depth" className="font-bold uppercase">
              {translate("audit:analysisDepth")}
            </Label>
            <Select
              value={scanConfig.analysis_depth}
              onValueChange={(value: "basic" | "standard" | "deep") =>
                onUpdate({ analysis_depth: value })
              }
            >
              <SelectTrigger
                id="analysis_depth"
                className="retro-input h-10 rounded-none border-2 border-border shadow-none focus:ring-0"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="rounded-none border-2 border-border shadow-[4px_4px_0px_0px_rgba(0,0,0,1)]">
                <SelectItem value="basic" className="font-mono">
                  {translate("audit:basicFast")}
                </SelectItem>
                <SelectItem value="standard" className="font-mono">
                  {translate("audit:standardRecommended")}
                </SelectItem>
                <SelectItem value="deep" className="font-mono">
                  {translate("audit:deepComprehensive")}
                </SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>
      </div>

      {/* 分析范围 */}
      <div className="space-y-2 border-t-2 border-dashed border-border pt-4">
        <Label className="font-bold uppercase">{translate("audit:analysisScope")}</Label>
        <div className="flex items-center justify-between p-3 border-2 border-border bg-background">
          <div>
            <p className="text-sm font-bold uppercase">
              {hasSelectedFiles
                ? translate("audit:selectedFilesSummary", { length: scanConfig.file_paths!.length })
                : translate("audit:fullScanAllFiles")}
            </p>
            <p className="text-xs text-muted-foreground font-bold">
              {hasSelectedFiles
                ? translate("audit:analyzeSelectedFilesOnly")
                : translate("audit:analyzeAllSourceFilesInTheProject")}
            </p>
          </div>
          <div className="flex space-x-2">
            {hasSelectedFiles && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => onUpdate({ file_paths: undefined })}
                className="retro-btn bg-background text-red-600 hover:bg-red-50 h-8"
              >
                {translate("common:reset")}
              </Button>
            )}
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onOpenFileSelection}
              className="retro-btn bg-background text-foreground hover:bg-background h-8"
            >
              {hasSelectedFiles ? translate("audit:changeSelection") : translate("common:selectFiles")}
            </Button>
          </div>
        </div>
      </div>

      {/* 分析深度说明 */}
      <DepthExplanation />
    </div>
  );
}

function CheckboxOption({
  checked,
  onChange,
  label,
  description,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  description: string;
}) {
  return (
    <div className="flex items-center space-x-3 p-3 border-2 border-border bg-background">
      <Checkbox
        checked={checked}
        onCheckedChange={(c) => onChange(!!c)}
        className="rounded-none border-2 border-border data-[state=checked]:bg-primary data-[state=checked]:text-foreground"
      />
      <div>
        <p className="text-sm font-bold uppercase">{label}</p>
        <p className="text-xs text-muted-foreground font-bold">{description}</p>
      </div>
    </div>
  );
}

function DepthExplanation() {
  const { t: translate } = useTranslation();
  return (
    <div className="bg-amber-50 border-2 border-border p-4 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)]">
      <div className="flex items-start space-x-3">
        <AlertCircle className="w-5 h-5 text-amber-600 mt-0.5" />
        <div className="text-sm font-mono">
          <p className="font-bold text-amber-900 mb-2 uppercase">
            {translate("audit:depthGuide")}
          </p>
          <ul className="text-amber-800 space-y-1 text-xs font-bold">
            <li>
              • <strong>{translate("audit:basicScan")}</strong>{translate("audit:checksSyntaxAndCommonIssues")}
            </li>
            <li>
              • <strong>{translate("audit:standardScan")}</strong>{translate("audit:checksCodeQualitySecurityAndPerformance")}
            </li>
            <li>
              • <strong>{translate("audit:deepScan")}</strong>
              {translate("audit:alsoEvaluatesComplexityMaintainabilityAndOtherAdvancedMetrics")}
            </li>
          </ul>
        </div>
      </div>
    </div>
  );
}
