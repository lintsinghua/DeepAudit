/**
 * 项目工具函数
 * 用于统一处理项目类型判断和相关逻辑
 */

import i18n from "@/i18n";
import type { CreateProjectForm, Project, ProjectSourceType, RepositoryPlatform } from '@/shared/types';
import { REPOSITORY_PLATFORM_LABELS } from '@/shared/constants/projectTypes';

/**
 * 判断项目是否为仓库类型
 */
export function isRepositoryProject(project: Project): boolean {
  return project.source_type === 'repository';
}

/**
 * 判断项目是否为ZIP上传类型
 */
export function isZipProject(project: Project): boolean {
  return project.source_type === 'zip';
}

/**
 * 获取项目来源类型的显示名称
 */
export function getSourceTypeLabel(sourceType: ProjectSourceType): string {
  const labels: Record<ProjectSourceType, string> = {
    repository: i18n.t("common:remoteRepository"),
    zip: i18n.t("common:zipUpload")
  };
  return labels[sourceType] || i18n.t("common:unknown");
}

/**
 * 获取项目来源类型的英文标签
 */
export function getSourceTypeBadge(sourceType: ProjectSourceType): string {
  const badges: Record<ProjectSourceType, string> = {
    repository: 'REPO',
    zip: 'ZIP'
  };
  return badges[sourceType] || 'UNKNOWN';
}

/**
 * 获取仓库平台的显示名称
 */
export function getRepositoryPlatformLabel(platform?: string): string {
  return REPOSITORY_PLATFORM_LABELS[platform as keyof typeof REPOSITORY_PLATFORM_LABELS] || REPOSITORY_PLATFORM_LABELS.other;
}

export function defaultRepositoryPlatform(url?: string): RepositoryPlatform {
  if (url) {
    try {
      const { protocol, hostname, pathname } = new URL(url);
      if (protocol === 'https:' || protocol === 'http:') {
        if (hostname === 'bitbucket.org' && pathname !== '/') return 'bitbucket';
        if (!['github.com', 'gitlab.com', 'bitbucket.org'].includes(hostname)
            && /^\/(r|summary)\/[^/]/.test(pathname)) return 'gitblit';
      }
    } catch {
      // Keep the selected platform for SSH addresses and URLs still being typed.
    }
  }
  return 'github';
}

export function withRepositoryUrl(form: CreateProjectForm, url: string): CreateProjectForm {
  const updated = { ...form, repository_url: url };
  try {
    const { protocol, hostname, pathname } = new URL(url);
    if ((protocol === 'https:' || protocol === 'http:') && hostname === 'bitbucket.org' && pathname !== '/') {
      updated.repository_type = 'bitbucket';
    }
  } catch {
    // Keep the selected platform for SSH addresses and URLs still being typed.
  }
  return updated;
}

export function repositoryUrlPlaceholder(platform?: RepositoryPlatform): string {
  if (platform === 'bitbucket') return 'https://bitbucket.org/workspace/repo';
  if (platform === 'gitblit') return 'https://gitblit.example.com/r/group/repo.git';
  if (platform === 'other') return 'git@github.com:user/repo.git';
  return 'https://github.com/user/repo';
}

/**
 * 判断项目是否可以选择分支（仅仓库类型项目）
 */
export function canSelectBranch(project: Project): boolean {
  return isRepositoryProject(project) && !!project.repository_url;
}

/**
 * 判断项目是否需要上传ZIP文件进行扫描
 */
export function requiresZipUpload(project: Project): boolean {
  return isZipProject(project);
}

/**
 * 获取项目扫描方式的描述
 */
export function getScanMethodDescription(project: Project): string {
  if (isRepositoryProject(project)) {
    return i18n.t("projects:fetchCodeFrom", { value1: getRepositoryPlatformLabel(project.repository_type) });
  }
  return i18n.t("projects:uploadAZipFileToScan");
}

/**
 * 验证项目配置是否完整
 */
export function validateProjectConfig(project: Project): { valid: boolean; errors: string[] } {
  const errors: string[] = [];

  if (!project.name?.trim()) {
    errors.push(i18n.t("projects:enterAProjectName"));
  }

  if (isRepositoryProject(project)) {
    if (!project.repository_url?.trim()) {
      errors.push(i18n.t("projects:enterARepositoryUrl"));
    }
  }

  return {
    valid: errors.length === 0,
    errors
  };
}
