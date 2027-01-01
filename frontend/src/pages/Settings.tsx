/**
 * Personal Settings Page
 * Cyberpunk Terminal Aesthetic
 */

import { useTranslation } from "react-i18next";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { DatabaseManager } from "@/components/database/DatabaseManager";
import { SystemConfig } from "@/components/system/SystemConfig";
import { AppearanceSettings } from "@/components/system/AppearanceSettings";
import { Settings, Database, Palette, Terminal } from "lucide-react";

export default function SettingsPage() {
  const { t: translate } = useTranslation();
  return (
    <div className="space-y-6 p-6 cyber-bg-elevated min-h-screen font-mono relative">
      {/* Grid background */}
      <div className="absolute inset-0 cyber-grid-subtle pointer-events-none" />

      {/* Header */}
      <div className="relative z-10">
        <div className="cyber-card p-0">
          <div className="cyber-card-header max-md:pl-14">
            <Terminal className="w-5 h-5 text-primary" />
            <h1 className="text-lg font-bold uppercase tracking-wider text-foreground">{translate("common:personalSettings")}</h1>
          </div>
        </div>
      </div>

      {/* Main Content Tabs */}
      <Tabs defaultValue="config" className="w-full relative z-10">
        <TabsList className="grid w-full grid-cols-3 bg-muted border border-border p-1 h-auto gap-1 rounded-lg mb-6">
          <TabsTrigger
            value="config"
            className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase h-auto min-h-11 py-2 text-muted-foreground motion-reduce:transition-none whitespace-normal rounded text-sm flex items-center gap-2"
          >
            <Settings className="w-4 h-4" />
            {translate("system:modelAndRepository")}
          </TabsTrigger>
          <TabsTrigger
            value="appearance"
            className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase h-auto min-h-11 py-2 text-muted-foreground motion-reduce:transition-none whitespace-normal rounded text-sm flex items-center gap-2"
          >
            <Palette className="w-4 h-4" />
            {translate("system:appearance")}
          </TabsTrigger>
          <TabsTrigger
            value="data"
            className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase h-auto min-h-11 py-2 text-muted-foreground motion-reduce:transition-none whitespace-normal rounded text-sm flex items-center gap-2"
          >
            <Database className="w-4 h-4" />
            {translate("system:personalData")}
          </TabsTrigger>
        </TabsList>

        {/* System Config */}
        <TabsContent value="config" className="data-[state=active]:flex flex-col gap-6">
          <SystemConfig />
        </TabsContent>

        {/* Appearance */}
        <TabsContent value="appearance" className="data-[state=active]:flex flex-col gap-6">
          <AppearanceSettings />
        </TabsContent>

        {/* Data Management */}
        <TabsContent value="data" className="space-y-6">
          <DatabaseManager />
        </TabsContent>
      </Tabs>
    </div>
  );
}
