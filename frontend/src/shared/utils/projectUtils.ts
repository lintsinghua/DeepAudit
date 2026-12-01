/**
 * 项目工具函数
 * 用于统一处理项目类型判断和相关逻辑
 */

import i18n from "@/i18n";
import type { Project, ProjectSourceType } from '@/shared/types';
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
