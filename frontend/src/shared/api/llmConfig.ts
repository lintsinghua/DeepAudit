export type ProviderCategory = "international" | "aggregator" | "china" | "local" | "custom";
export type ReasoningEffort = "" | "none" | "low" | "medium" | "high" | "xhigh" | "max";

export interface LLMProvider {
  id: string;
  name: string;
  category: ProviderCategory;
  adapter: "litellm" | "native";
  defaultModel: string;
  models: string[];
  defaultBaseUrl: string;
  requiresApiKey: boolean;
  requiresBaseUrl: boolean;
  supportsReasoningEffort: boolean;
}

export interface LLMSettings {
  llmProvider: string;
  llmApiKey: string;
  llmModel: string;
  llmBaseUrl: string;
  llmTimeout: number;
  llmTemperature: number;
  llmTopP?: number | null;
  llmMaxTokens: number;
  llmReasoningEffort: ReasoningEffort;
  llmCustomHeaders: string;
  ollamaBaseUrl: string;
  subAgentTimeout: number;
  toolTimeout: number;
  agentTimeout: number;
  llmFirstTokenTimeout: number;
  llmStreamTimeout: number;
}

export interface OtherSettings {
  githubToken: string;
  gitlabToken: string;
  giteaToken: string;
  bitbucketToken: string;
  gitblitToken: string;
  maxAnalyzeFiles: number;
  llmConcurrency: number;
  llmGapMs: number;
  outputLanguage: string;
}

export interface UserConfigUpdate {
  llmConfig?: Partial<LLMSettings>;
  otherConfig?: Partial<OtherSettings>;
}

export interface UserConfigResponse {
  llmConfig: Partial<LLMSettings>;
  otherConfig: Partial<OtherSettings>;
  id: string;
  user_id: string;
  created_at: string;
  updated_at?: string;
  hasEnvApiKey?: boolean;
  envProvider?: string;
  allowCustomEndpoints?: boolean;
}
