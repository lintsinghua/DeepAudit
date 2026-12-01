/**
 * 数据库状态指示器
 * 显示当前使用的数据库模式
 */

import { useTranslation } from "react-i18next";
import { Database, Cloud, Eye, Server } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { dbMode } from '@/shared/config/database';

export function DatabaseStatus() {
  const { t: translate } = useTranslation();
  const getStatusConfig = () => {
    switch (dbMode) {
      case 'api':
        return {
          icon: Server,
          label: translate("system:backendDatabase"),
          variant: 'default' as const,
          description: translate("system:dataIsStoredInThePostgresqlBackend")
        };
      case 'local':
        return {
          icon: Database,
          label: translate("system:localDatabase"),
          variant: 'default' as const,
          description: translate("system:dataIsStoredInThisBrowser")
        };
      case 'supabase':
        return {
          icon: Cloud,
          label: translate("system:supabaseCloud"),
          variant: 'secondary' as const,
          description: translate("system:dataIsStoredInTheCloudDeprecated")
        };
      case 'demo':
        return {
          icon: Eye,
          label: translate("common:demoMode"),
          variant: 'outline' as const,
          description: translate("system:demoDataIsTemporary")
        };
      default:
        return {
          icon: Database,
          label: translate("system:unknownMode"),
          variant: 'destructive' as const,
          description: ''
        };
    }
  };

  const config = getStatusConfig();
  const Icon = config.icon;

  return (
    <Badge variant={config.variant} className="gap-1.5">
      <Icon className="h-3 w-3" />
      {config.label}
    </Badge>
  );
}

export function DatabaseStatusDetail() {
  const { t: translate } = useTranslation();
  const getStatusConfig = () => {
    switch (dbMode) {
      case 'api':
        return {
          icon: Server,
          label: translate("system:backendDatabaseMode"),
          variant: 'default' as const,
          description: translate("system:dataIsStoredInPostgresqlAndAccessedThroughThe"),
          tips: translate("system:allDatabaseOperationsUseTheBackendApiAndRequire")
        };
      case 'local':
        return {
          icon: Database,
          label: translate("system:localDatabaseMode"),
          variant: 'default' as const,
          description: translate("system:dataStaysOnThisDeviceInIndexeddb"),
          tips: translate("system:exportBackupsRegularly")
        };
      case 'supabase':
        return {
          icon: Cloud,
          label: translate("system:supabaseCloudModeDeprecated"),
          variant: 'secondary' as const,
          description: translate("system:switchToBackendDatabaseModeToContinue"),
          tips: translate("system:storageHasMovedToPostgresql")
        };
      case 'demo':
        return {
          icon: Eye,
          label: translate("common:demoMode"),
          variant: 'outline' as const,
          description: translate("system:changesToBuiltInDemoDataAreTemporary"),
          tips: translate("system:configureADatabaseToSaveYourData")
        };
      default:
        return {
          icon: Database,
          label: translate("system:unknownMode"),
          variant: 'destructive' as const,
          description: translate("system:invalidDatabaseConfiguration"),
          tips: ''
        };
    }
  };

  const config = getStatusConfig();
  const Icon = config.icon;

  return (
    <div className="flex items-start gap-3 rounded-lg border p-4">
      <div className="rounded-full bg-muted p-2">
        <Icon className="h-5 w-5" />
      </div>
      <div className="flex-1 space-y-1">
        <div className="flex items-center gap-2">
          <h4 className="text-sm font-semibold">{config.label}</h4>
          <Badge variant={config.variant} className="text-xs">
            {dbMode}
          </Badge>
        </div>
        <p className="text-sm text-muted-foreground">{config.description}</p>
        {config.tips && (
          <p className="text-xs text-muted-foreground italic">{config.tips}</p>
        )}
      </div>
    </div>
  );
}
