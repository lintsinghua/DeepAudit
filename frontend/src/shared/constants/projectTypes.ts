/**
 * 项目类型相关常量
 */

import i18n from "@/i18n";
import type { ProjectSourceType, RepositoryPlatform } from '@/shared/types';

// 项目来源类型选项
export const PROJECT_SOURCE_TYPES: Array<{
  value: ProjectSourceType;
  label: string;
  description: string;
}> = [
    {
      value: 'repository',
      get label() { return i18n.t("common:remoteRepository"); },
      get description() { return i18n.t("projects:fetchCodeFromARemoteRepositorySuchAsGithub"); }
    },
    {
      value: 'zip',
      get label() { return i18n.t("common:zipUpload"); },
      get description() { return i18n.t("projects:uploadALocalZipArchiveToScan"); }
    }
  ];

// 仓库平台显示名称
export const REPOSITORY_PLATFORM_LABELS: Record<RepositoryPlatform, string> = {
  github: 'GitHub',
  gitlab: 'GitLab',
  gitea: 'Gitea',
  bitbucket: 'Bitbucket',
  gitblit: 'Gitblit',
  get other() { return i18n.t("projects:other"); },
};

// 仓库平台选项
export const REPOSITORY_PLATFORMS: Array<{
  value: RepositoryPlatform;
  label: string;
  icon?: string;
}> = (Object.keys(REPOSITORY_PLATFORM_LABELS) as RepositoryPlatform[]).map(value => ({
  value,
  get label() { return REPOSITORY_PLATFORM_LABELS[value]; }
}));

// 项目来源类型的颜色配置
export const SOURCE_TYPE_COLORS: Record<ProjectSourceType, {
  bg: string;
  text: string;
  border: string;
}> = {
  repository: {
    bg: 'bg-blue-100',
    text: 'text-blue-800',
    border: 'border-blue-300'
  },
  zip: {
    bg: 'bg-amber-100',
    text: 'text-amber-800',
    border: 'border-amber-300'
  }
};

// 仓库平台的颜色配置
export const PLATFORM_COLORS: Record<RepositoryPlatform, {
  bg: string;
  text: string;
}> = {
  github: { bg: 'bg-foreground', text: 'text-background' },
  gitlab: { bg: 'bg-orange-500', text: 'text-white' },
  gitea: { bg: 'bg-green-600', text: 'text-white' },
  bitbucket: { bg: 'bg-blue-600', text: 'text-white' },
  gitblit: { bg: 'bg-sky-600', text: 'text-white' },
  other: { bg: 'bg-muted-foreground', text: 'text-background' }
};
