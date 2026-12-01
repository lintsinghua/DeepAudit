import { useTranslation } from "react-i18next";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { EngineMode } from "@/shared/api/agentTasks";
import { cn } from "@/shared/utils/utils";

export interface AgentEngineConfigValues {
  engine: EngineMode;
  concurrency: string;
  budget: string;
  timeout: string;
  name?: string;
  description?: string;
  targets?: string;
}

interface AgentEngineOptionsProps {
  engine: EngineMode;
  onEngineChange: (value: EngineMode) => void;
  concurrency: string;
  onConcurrencyChange: (value: string) => void;
  budget: string;
  onBudgetChange: (value: string) => void;
  timeout: string;
  onTimeoutChange: (value: string) => void;
  disabled?: boolean;
}

export function AgentEngineOptions({
  engine,
  onEngineChange,
  concurrency,
  onConcurrencyChange,
  budget,
  onBudgetChange,
  timeout,
  onTimeoutChange,
  disabled = false,
}: AgentEngineOptionsProps) {
  const { t: translate } = useTranslation();

  const engines: { id: EngineMode; label: string; detail: string }[] = [
    {
      id: "standard",
      label: translate("agent:standardEngineRecommended"),
      detail: translate("agent:treeSitterOfflineSastAndOnDemandLspLayer"),
    },
    {
      id: "deep_joern",
      label: translate("agent:deepAnalysisJoern"),
      detail: translate("agent:layerAAndCrossFileTaintAnalysisWithJoern"),
    },
    {
      id: "deep_codeql",
      label: translate("agent:deepAnalysisCodeql"),
      detail: "Layer A + GitHub CodeQL CLI",
    },
  ];

  const numericFields = [
    {
      key: "concurrency",
      label: translate("agent:maximumConcurrency"),
      value: concurrency,
      set: onConcurrencyChange,
      min: 1,
      max: 16,
    },
    {
      key: "tokens",
      label: translate("agent:tokenBudget"),
      value: budget,
      set: onBudgetChange,
      min: 0,
    },
    {
      key: "timeout",
      label: translate("agent:timeoutSeconds"),
      value: timeout,
      set: onTimeoutChange,
      min: 0,
      max: 86400,
    },
  ];

  return (
    <div className="space-y-4">
      <fieldset className="space-y-2" disabled={disabled}>
        <legend className="mb-2 text-xs font-mono font-bold uppercase text-muted-foreground">
          {translate("agent:analysisEngine")}
        </legend>
        {engines.map((item) => (
          <label
            key={item.id}
            className={cn(
              "flex cursor-pointer items-start gap-3 rounded-lg border border-border px-3 py-2.5 transition-colors hover:border-primary/40 focus-within:ring-2 focus-within:ring-primary",
              engine === item.id && "border-primary/60 bg-primary/10"
            )}
          >
            <input
              type="radio"
              className="mt-1 accent-primary focus:outline-none"
              name="engine_mode"
              value={item.id}
              checked={engine === item.id}
              onChange={() => onEngineChange(item.id)}
              disabled={disabled}
            />
            <span className="min-w-0">
              <strong className="block font-mono text-sm font-semibold text-foreground">
                {item.label}
              </strong>
              <span className="block font-mono text-xs text-muted-foreground">
                {item.detail}
              </span>
            </span>
          </label>
        ))}
        {engine === "deep_codeql" && (
          <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 font-mono text-xs leading-relaxed text-amber-700 dark:text-amber-300">
            {translate("agent:freeCodeqlRepositoryAnalysisIsAvailableForEligibleOpen")}{" "}
            <a
              className="underline underline-offset-2"
              href="https://github.com/github/codeql-cli-binaries/blob/main/LICENSE.md"
              target="_blank"
              rel="noreferrer"
            >
              {translate("agent:githubCodeqlLicenseTerms")}
            </a>
          </p>
        )}
      </fieldset>

      <fieldset disabled={disabled}>
        <legend className="mb-2 text-xs font-mono font-bold uppercase text-muted-foreground">
          {translate("agent:concurrencyAndBudget")}
        </legend>
        <div className="grid grid-cols-3 gap-2.5">
          {numericFields.map((field) => (
            <label
              key={field.key}
              className="space-y-1 font-mono text-xs text-muted-foreground"
            >
              <span className="block">{field.label}</span>
              <Input
                type="number"
                required
                min={field.min}
                max={field.max}
                step="1"
                value={field.value}
                onChange={(e) => field.set(e.target.value)}
                disabled={disabled}
                className="h-9 cyber-input px-2.5 font-mono text-sm text-foreground"
              />
            </label>
          ))}
        </div>
        <p className="mt-1.5 font-mono text-xs text-muted-foreground">
          {translate("agent:deepScansCoverTheEntireRepositoryAndRelatedVariants")}
        </p>
        <p className="mt-1 font-mono text-xs leading-relaxed text-muted-foreground/85">
          {translate("agent:tokenBudgetReferenceHint")}
        </p>
      </fieldset>
    </div>
  );
}

interface AgentMetadataFieldsProps {
  name: string;
  onNameChange: (value: string) => void;
  defaultNamePlaceholder: string;
  description: string;
  onDescriptionChange: (value: string) => void;
  targets: string;
  onTargetsChange: (value: string) => void;
  disabled?: boolean;
}

export function AgentMetadataFields({
  name,
  onNameChange,
  defaultNamePlaceholder,
  description,
  onDescriptionChange,
  targets,
  onTargetsChange,
  disabled = false,
}: AgentMetadataFieldsProps) {
  const { t: translate } = useTranslation();

  return (
    <div className="space-y-3">
      <label className="block space-y-1 font-mono text-xs text-muted-foreground">
        <span>{translate("agent:taskName")}</span>
        <Input
          value={name}
          maxLength={255}
          disabled={disabled}
          onChange={(e) => onNameChange(e.target.value)}
          placeholder={defaultNamePlaceholder}
          className="h-9 cyber-input font-mono text-sm"
        />
      </label>
      <label className="block space-y-1 font-mono text-xs text-muted-foreground">
        <span>{translate("agent:taskDescription")}</span>
        <Textarea
          value={description}
          disabled={disabled}
          onChange={(e) => onDescriptionChange(e.target.value)}
          rows={2}
          className="cyber-input font-mono text-sm"
        />
      </label>
      <label className="block space-y-1 font-mono text-xs text-muted-foreground">
        <span>{translate("agent:targetVulnerabilityTypesOnePerLine")}</span>
        <Textarea
          value={targets}
          disabled={disabled}
          onChange={(e) => onTargetsChange(e.target.value)}
          placeholder={translate("agent:useDefaultTypes")}
          rows={2}
          className="cyber-input font-mono text-sm"
        />
      </label>
    </div>
  );
}
