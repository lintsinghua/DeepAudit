import i18n from "@/i18n";
import type { CodeAnalysisResult } from "@/shared/types";
import { apiClient } from "@/shared/api/serverClient";
import { SUPPORTED_LANGUAGES } from '@/shared/constants';

export class CodeAnalysisEngine {
  static getSupportedLanguages(): string[] {
    return [...SUPPORTED_LANGUAGES];
  }

  static async analyzeCode(code: string, language: string, promptTemplateId?: string): Promise<CodeAnalysisResult> {
    try {
      const response = await apiClient.post('/scan/instant', { 
        code, 
        language,
        prompt_template_id: promptTemplateId || undefined,
      });
      return response.data;
    } catch (error: any) {
      console.error('Analysis failed:', error);
      throw new Error(error.response?.data?.detail || i18n.t("common:uiAnalysisFailed"));
    }
  }
}
