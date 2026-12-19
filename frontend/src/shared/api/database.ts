import type { LLMProvider, UserConfigResponse, UserConfigUpdate } from "./llmConfig";
import { isAxiosError } from "axios";
import i18n, { uiLocale } from "@/i18n";
import { apiClient } from "./serverClient";
import type {
  Project,
  ProjectScope,
  AuditTask,
  AuditIssue,
  InstantAnalysis,
  CreateProjectForm,
  CreateAuditTaskForm
} from "../types/index";

interface ProjectFilters {
  search?: string;
  source_type?: string;
  scope?: ProjectScope;
}

interface ProjectListParams extends ProjectFilters {
  skip?: number;
  limit?: number;
}

export const api = {
  // ==================== Project 相关方法 ====================

  async getProjects(params?: ProjectListParams): Promise<Project[]> {
    return (await api.getProjectsPage(params)).items;
  },

  async getProjectsPage(params?: ProjectListParams): Promise<{ items: Project[]; total: number }> {
    const { data, headers } = params
      ? await apiClient.get<Project[]>('/projects/', { params })
      : await apiClient.get<Project[]>('/projects/');
    const total = Number(headers?.['x-total-count'] ?? headers?.['X-Total-Count'] ?? data.length);
    return { items: data, total: Number.isSafeInteger(total) && total >= 0 ? total : data.length };
  },

  async getAllProjects(params?: ProjectFilters): Promise<Project[]> {
    const projects: Project[] = [];
    while (true) {
      const { items, total } = await api.getProjectsPage({ ...params, skip: projects.length, limit: 500 });
      projects.push(...items);
      if (items.length === 0 || projects.length >= total) return projects;
    }
  },

  async getProjectById(id: string): Promise<Project | null> {
    try {
      const res = await apiClient.get(`/projects/${id}`);
      return res.data;
    } catch (e) {
      return null;
    }
  },

  async getProjectFiles(id: string, branch?: string, excludePatterns?: string[]): Promise<Array<{ path: string; size: number }>> {
    try {
      const params: Record<string, string> = {};
      if (branch) params.branch = branch;
      if (excludePatterns && excludePatterns.length > 0) {
        params.exclude_patterns = JSON.stringify(excludePatterns);
      }
      const res = await apiClient.get(`/projects/${id}/files`, { params });
      return res.data;
    } catch (e) {
      return [];
    }
  },

  async getProjectBranches(id: string): Promise<{ branches: string[]; default_branch: string; error?: string }> {
    try {
      const res = await apiClient.get(`/projects/${id}/branches`);
      return res.data;
    } catch (e) {
      return { branches: ["main"], default_branch: "main", error: String(e) };
    }
  },

  async uploadProjectZip(id: string, file: File): Promise<{ message: string; original_filename: string; file_size: number }> {
    const formData = new FormData();
    formData.append('file', file);
    const res = await apiClient.post(`/projects/${id}/zip`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' }
    });
    return res.data;
  },

  async createProject(project: CreateProjectForm & { owner_id?: string }): Promise<Project> {
    const res = await apiClient.post('/projects/', {
      name: project.name,
      description: project.description,
      source_type: project.source_type || 'repository',
      repository_url: project.repository_url,
      repository_type: project.repository_type,
      default_branch: project.default_branch,
      programming_languages: project.programming_languages,
    });
    return res.data;
  },

  async updateProject(id: string, updates: Partial<CreateProjectForm>): Promise<Project> {
    const res = await apiClient.put(`/projects/${id}`, updates);
    return res.data;
  },

  async deleteProject(id: string): Promise<void> {
    await apiClient.delete(`/projects/${id}`);
  },

  async getDeletedProjects(): Promise<Project[]> {
    const res = await apiClient.get('/projects/deleted');
    return res.data;
  },

  async restoreProject(id: string): Promise<void> {
    await apiClient.post(`/projects/${id}/restore`);
  },

  async permanentlyDeleteProject(id: string): Promise<void> {
    await apiClient.delete(`/projects/${id}/permanent`);
  },

  // ==================== AuditTask 相关方法 ====================

  async getAuditTasks(projectId?: string): Promise<AuditTask[]> {
    const params = projectId ? { project_id: projectId } : {};
    const res = await apiClient.get('/tasks/', { params });
    return res.data;
  },

  async getAuditTaskById(id: string): Promise<AuditTask | null> {
    try {
      const res = await apiClient.get(`/tasks/${id}`);
      return res.data;
    } catch (e) {
      return null;
    }
  },

  async createAuditTask(task: CreateAuditTaskForm & { created_by?: string }): Promise<AuditTask> {
    // Trigger scan on the project
    const scanRequest = {
      file_paths: task.scan_config?.file_paths,
      full_scan: !task.scan_config?.file_paths || task.scan_config.file_paths.length === 0,
      exclude_patterns: task.exclude_patterns || [],
      branch_name: task.branch_name,
      rule_set_id: task.scan_config?.rule_set_id,
      prompt_template_id: task.scan_config?.prompt_template_id,
    };
    const res = await apiClient.post(`/projects/${task.project_id}/scan`, scanRequest);
    // Fetch the created task
    const taskRes = await apiClient.get(`/tasks/${res.data.task_id}`);
    return taskRes.data;
  },

  async cancelAuditTask(id: string): Promise<void> {
    await apiClient.post(`/tasks/${id}/cancel`);
  },

  // ==================== AuditIssue 相关方法 ====================

  async getAuditIssues(taskId: string): Promise<AuditIssue[]> {
    const res = await apiClient.get(`/tasks/${taskId}/issues`);
    return res.data;
  },

  async updateAuditIssue(taskId: string, issueId: string, updates: Partial<AuditIssue>): Promise<AuditIssue> {
    const res = await apiClient.patch(`/tasks/${taskId}/issues/${issueId}`, updates);
    return res.data;
  },

  // ==================== InstantAnalysis 相关方法 ====================

  async getInstantAnalyses(_userId?: string): Promise<InstantAnalysis[]> {
    try {
      const res = await apiClient.get('/scan/instant/history');
      return res.data;
    } catch (e) {
      return [];
    }
  },

  async deleteInstantAnalysis(analysisId: string): Promise<void> {
    await apiClient.delete(`/scan/instant/history/${analysisId}`);
  },

  async deleteAllInstantAnalyses(): Promise<void> {
    await apiClient.delete('/scan/instant/history');
  },

  // ==================== 报告导出方法 ====================

  async exportTaskReportMarkdown(taskId: string): Promise<Blob> {
    const res = await apiClient.get<Blob>(`/tasks/${encodeURIComponent(taskId)}/report/markdown`, {
      params: { locale: uiLocale() },
      responseType: 'blob'
    });
    return res.data;
  },

  async exportTaskReportPDF(taskId: string): Promise<Blob> {
    const res = await apiClient.get(`/tasks/${taskId}/report/pdf`, {
      params: { locale: uiLocale() },
      responseType: 'blob'
    });
    return res.data;
  },

  async exportInstantReportPDF(analysisId: string): Promise<Blob> {
    const res = await apiClient.get(`/scan/instant/history/${analysisId}/report/pdf`, {
      params: { locale: uiLocale() },
      responseType: 'blob'
    });
    return res.data;
  },

  // ==================== 统计相关方法 ====================

  async getTaskStats(): Promise<{ issues_by_type: Record<string, number> }> {
    const res = await apiClient.get('/tasks/stats');
    return res.data;
  },

  async getProjectStats(scope?: ProjectScope): Promise<{
    total_projects: number;
    active_projects: number;
    total_tasks: number;
    completed_tasks: number;
    total_issues: number;
    resolved_issues: number;
    avg_quality_score: number;
  }> {
    try {
      const res = scope
        ? await apiClient.get('/projects/stats', { params: { scope } })
        : await apiClient.get('/projects/stats');
      return res.data;
    } catch (e) {
      return {
        total_projects: 0,
        active_projects: 0,
        total_tasks: 0,
        completed_tasks: 0,
        total_issues: 0,
        resolved_issues: 0,
        avg_quality_score: 0
      };
    }
  },

  // ==================== 用户配置相关方法 ====================

  async getDefaultConfig(): Promise<{
    llmConfig: UserConfigResponse["llmConfig"];
    otherConfig: UserConfigResponse["otherConfig"];
  } | null> {
    try {
      const res = await apiClient.get('/config/defaults');
      return res.data;
    } catch (e) {
      console.error('Failed to get default config:', e);
      return null;
    }
  },

  async getUserConfig(): Promise<UserConfigResponse | null> {
    try {
      const res = await apiClient.get('/config/me');
      return res.data;
    } catch (error) {
      if (isAxiosError(error) && error.response?.status === 404) return null;
      throw error;
    }
  },

  async updateUserConfig(config: UserConfigUpdate): Promise<UserConfigResponse> {
    const res = await apiClient.put('/config/me', config);
    return res.data;
  },

  async deleteUserConfig(): Promise<void> {
    await apiClient.delete('/config/me');
  },

  async testLLMConnection(params: {
    provider: string;
    apiKey?: string;
    topP?: number | null;
    reasoningEffort?: string;
    customHeaders?: string;
    model?: string;
    baseUrl?: string;
  }): Promise<{
    success: boolean;
    message: string;
    model?: string;
    response?: string;
    debug?: Record<string, unknown>;
  }> {
    const res = await apiClient.post('/config/test-llm', params);
    return res.data;
  },

  async getLLMProviders(): Promise<{ providers: LLMProvider[] }> {
    const res = await apiClient.get('/config/llm-providers');
    return res.data;
  },

  // ==================== 数据库管理相关方法 ====================

  async exportDatabase(): Promise<{
    export_date: string;
    user_id: string;
    data: any;
  }> {
    const res = await apiClient.get('/database/export');
    return res.data;
  },

  async importDatabase(file: File): Promise<{
    message: string;
    imported: {
      projects: number;
      tasks: number;
      issues: number;
      analyses: number;
      config: number;
    };
  }> {
    const formData = new FormData();
    formData.append('file', file);

    const res = await apiClient.post('/database/import', formData, {
      headers: {
        'Content-Type': 'multipart/form-data',
      },
    });
    return res.data;
  },

  async clearDatabase(): Promise<{
    message: string;
    deleted: {
      projects: number;
      tasks: number;
      issues: number;
      analyses: number;
      config: number;
    };
  }> {
    const res = await apiClient.delete('/database/clear');
    return res.data;
  },

  // ==================== 数据库统计和健康检查 ====================

  async getDatabaseStats(): Promise<{
    total_projects: number;
    active_projects: number;
    total_tasks: number;
    completed_tasks: number;
    pending_tasks: number;
    running_tasks: number;
    failed_tasks: number;
    total_issues: number;
    open_issues: number;
    resolved_issues: number;
    critical_issues: number;
    high_issues: number;
    medium_issues: number;
    low_issues: number;
    total_analyses: number;
    total_members: number;
    has_config: boolean;
  }> {
    try {
      const res = await apiClient.get('/database/stats');
      return res.data;
    } catch (e) {
      return {
        total_projects: 0,
        active_projects: 0,
        total_tasks: 0,
        completed_tasks: 0,
        pending_tasks: 0,
        running_tasks: 0,
        failed_tasks: 0,
        total_issues: 0,
        open_issues: 0,
        resolved_issues: 0,
        critical_issues: 0,
        high_issues: 0,
        medium_issues: 0,
        low_issues: 0,
        total_analyses: 0,
        total_members: 0,
        has_config: false,
      };
    }
  },

  async checkDatabaseHealth(): Promise<{
    status: 'healthy' | 'warning' | 'error';
    database_connected: boolean;
    total_records: number;
    last_backup_date: string | null;
    issues: string[];
    warnings: string[];
  }> {
    try {
      const res = await apiClient.get('/database/health');
      return res.data;
    } catch (e) {
      return {
        status: 'error',
        database_connected: false,
        total_records: 0,
        last_backup_date: null,
        issues: [i18n.t("system:couldNotConnectToTheDatabase")],
        warnings: [],
      };
    }
  }
};
