/**
 * Recycle Bin Page
 * Cyberpunk Terminal Aesthetic
 */

import { uiLocale } from "@/i18n";
import { useTranslation } from "react-i18next";
import { useState, useEffect } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import {
  Search,
  GitBranch,
  Calendar,
  Users,
  ExternalLink,
  Trash2,
  RotateCcw,
  AlertTriangle,
  Inbox,
} from "lucide-react";
import { api } from "@/shared/config/database";
import type { Project } from "@/shared/types";
import { toast } from "sonner";
import { isRepositoryProject, getSourceTypeBadge } from "@/shared/utils/projectUtils";

export default function RecycleBin() {
  const { t: translate } = useTranslation();
  const [deletedProjects, setDeletedProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState("");
  const [showRestoreDialog, setShowRestoreDialog] = useState(false);
  const [showPermanentDeleteDialog, setShowPermanentDeleteDialog] = useState(false);
  const [selectedProject, setSelectedProject] = useState<Project | null>(null);

  useEffect(() => {
    loadDeletedProjects();
  }, []);

  const loadDeletedProjects = async () => {
    try {
      setLoading(true);
      const data = await api.getDeletedProjects();
      setDeletedProjects(data);
    } catch (error) {
      console.error('Failed to load deleted projects:', error);
      toast.error(translate("dashboard:couldNotLoadDeletedProjects"));
    } finally {
      setLoading(false);
    }
  };

  const handleRestoreClick = (project: Project) => {
    setSelectedProject(project);
    setShowRestoreDialog(true);
  };

  const handlePermanentDeleteClick = (project: Project) => {
    setSelectedProject(project);
    setShowPermanentDeleteDialog(true);
  };

  const handleConfirmRestore = async () => {
    if (!selectedProject) return;

    try {
      await api.restoreProject(selectedProject.id);
      toast.success(translate("dashboard:projectRestored", { name: selectedProject.name }));
      setShowRestoreDialog(false);
      setSelectedProject(null);
      loadDeletedProjects();
    } catch (error) {
      console.error('Failed to restore project:', error);
      toast.error(translate("dashboard:couldNotRestoreProject"));
    }
  };

  const handleConfirmPermanentDelete = async () => {
    if (!selectedProject) return;

    try {
      await api.permanentlyDeleteProject(selectedProject.id);

      toast.success(translate("dashboard:projectPermanentlyDeleted", { name: selectedProject.name }));
      setShowPermanentDeleteDialog(false);
      setSelectedProject(null);
      loadDeletedProjects();
    } catch (error) {
      console.error('Failed to permanently delete project:', error);
      toast.error(translate("dashboard:couldNotPermanentlyDeleteProject"));
    }
  };

  const filteredProjects = deletedProjects.filter(project =>
    project.name.toLowerCase().includes(searchTerm.toLowerCase()) ||
    project.description?.toLowerCase().includes(searchTerm.toLowerCase())
  );

  const getRepositoryIcon = (type?: string) => {
    switch (type) {
      case 'github': return '🐙';
      case 'gitlab': return '🦊';
      default: return '📁';
    }
  };

  const formatDate = (dateString: string) => {
    return new Date(dateString).toLocaleDateString(uiLocale());
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center min-h-screen cyber-bg-elevated">
        <div className="text-center space-y-4">
          <div className="loading-spinner mx-auto" />
          <p className="text-muted-foreground font-mono text-sm uppercase tracking-wider">{translate("common:loading")}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6 p-6 cyber-bg-elevated min-h-screen font-mono relative">
      {/* Grid background */}
      <div className="absolute inset-0 cyber-grid-subtle pointer-events-none" />

      {/* Search Bar */}
      <div className="cyber-card p-0 relative z-10">
        <div className="cyber-card-header">
          <Trash2 className="w-5 h-5 text-rose-700 dark:text-rose-400" />
          <h3 className="text-lg font-bold uppercase tracking-wider text-foreground">{translate("common:recycleBin")}</h3>
          <Badge className="ml-2 cyber-badge-muted">{deletedProjects.length} {translate("dashboard:projects")}</Badge>
        </div>
        <div className="p-4">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 text-muted-foreground w-4 h-4" />
            <Input
              placeholder={translate("dashboard:searchDeletedProjects")}
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="!pl-10 cyber-input h-10"
            />
          </div>
        </div>
      </div>

      {/* Projects Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 relative z-10">
        {filteredProjects.length > 0 ? (
          filteredProjects.map((project) => (
            <div key={project.id} className="cyber-card p-0 hover:border-border transition-all group">
              {/* Project Header */}
              <div className="p-4 border-b border-border bg-muted/50">
                <div className="flex items-start justify-between">
                  <div className="flex items-center space-x-3">
                    <div className="w-10 h-10 bg-muted border border-border flex items-center justify-center text-lg rounded">
                      {getRepositoryIcon(project.repository_type)}
                    </div>
                    <div>
                      <h3 className="text-base font-bold uppercase text-foreground truncate max-w-[150px] group-hover:text-primary transition-colors">
                        {project.name}
                      </h3>
                      {project.description && (
                        <p className="text-xs text-muted-foreground mt-1 line-clamp-1">
                          {project.description}
                        </p>
                      )}
                    </div>
                  </div>
                  <div className="flex flex-col items-end gap-1">
                    <Badge className="cyber-badge-danger">{translate("dashboard:deleted")}</Badge>
                    <Badge className={`${isRepositoryProject(project) ? 'cyber-badge-info' : 'cyber-badge-warning'}`}>
                      {getSourceTypeBadge(project.source_type)}
                    </Badge>
                  </div>
                </div>
              </div>

              <div className="p-4 space-y-4">
                {/* Project Info */}
                <div className="space-y-3">
                  {isRepositoryProject(project) && project.repository_url && (
                    <div className="flex items-center text-xs text-muted-foreground">
                      <GitBranch className="w-4 h-4 mr-2 flex-shrink-0 text-muted-foreground" />
                      <a
                        href={project.repository_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="hover:text-primary transition-colors flex items-center truncate"
                      >
                        <span className="truncate">{project.repository_url.replace('https://', '')}</span>
                        <ExternalLink className="w-3 h-3 ml-1 flex-shrink-0" />
                      </a>
                    </div>
                  )}

                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <div className="flex items-center">
                      <Calendar className="w-4 h-4 mr-2 text-muted-foreground" />
                      {translate("dashboard:deletedOn")} {formatDate(project.updated_at)}
                    </div>
                    <div className="flex items-center">
                      <Users className="w-4 h-4 mr-2 text-muted-foreground" />
                      {project.owner?.full_name || translate("common:unknown")}
                    </div>
                  </div>
                </div>

                {/* Programming Languages */}
                {project.programming_languages && (
                  <div className="flex flex-wrap gap-2">
                    {JSON.parse(project.programming_languages).slice(0, 4).map((lang: string) => (
                      <Badge key={lang} className="cyber-badge-muted text-xs">
                        {lang}
                      </Badge>
                    ))}
                    {JSON.parse(project.programming_languages).length > 4 && (
                      <Badge className="cyber-badge-muted text-xs">
                        +{JSON.parse(project.programming_languages).length - 4}
                      </Badge>
                    )}
                  </div>
                )}

                {/* Action Buttons */}
                <div className="flex gap-2 pt-3 border-t border-border">
                  <Button
                    size="sm"
                    variant="outline"
                    className="flex-1 h-9 cyber-btn-outline text-emerald-700 dark:text-emerald-400 border-emerald-500/30 hover:bg-emerald-500/10 hover:border-emerald-500/50"
                    onClick={() => handleRestoreClick(project)}
                  >
                    <RotateCcw className="w-4 h-4 mr-2" />
                    {translate("common:restore")}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="flex-1 h-9 cyber-btn-outline text-rose-700 dark:text-rose-400 border-rose-500/30 hover:bg-rose-500/10 hover:border-rose-500/50"
                    onClick={() => handlePermanentDeleteClick(project)}
                  >
                    <Trash2 className="w-4 h-4 mr-2" />
                    {translate("dashboard:permanentlyDelete")}
                  </Button>
                </div>
              </div>
            </div>
          ))
        ) : (
          <div className="col-span-full cyber-card p-16">
            <div className="empty-state">
              <Inbox className="empty-state-icon" />
              <p className="empty-state-title">
                {searchTerm ? translate("common:noMatchingProjects") : translate("dashboard:recycleBinIsEmpty")}
              </p>
              <p className="empty-state-description">
                {searchTerm ? translate("dashboard:tryChangingYourSearch") : translate("dashboard:thereAreNoDeletedProjectsInTheRecycleBin")}
              </p>
            </div>
          </div>
        )}
      </div>

      {/* Restore Dialog */}
      <AlertDialog open={showRestoreDialog} onOpenChange={setShowRestoreDialog}>
        <AlertDialogContent className="cyber-card p-0 cyber-dialog max-w-md !fixed">
          <AlertDialogHeader className="cyber-card-header">
            <RotateCcw className="w-5 h-5 text-emerald-700 dark:text-emerald-400" />
            <AlertDialogTitle className="text-lg font-bold uppercase tracking-wider text-foreground">
              {translate("dashboard:restoreProject")}
            </AlertDialogTitle>
          </AlertDialogHeader>
          <AlertDialogDescription className="p-6 text-muted-foreground">
            {translate("dashboard:restoreProjectPrompt", { name: selectedProject?.name })}
            <br /><br />
            {translate("dashboard:theProjectWillReappearInTheProjectsListWith")}
          </AlertDialogDescription>
          <AlertDialogFooter className="p-4 border-t border-border flex gap-3">
            <AlertDialogCancel className="cyber-btn-outline">{translate("common:cancel")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleConfirmRestore}
              className="cyber-btn-primary bg-emerald-600 hover:bg-emerald-500 border-emerald-500"
            >
              {translate("dashboard:confirmRestore")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Permanent Delete Dialog */}
      <AlertDialog open={showPermanentDeleteDialog} onOpenChange={setShowPermanentDeleteDialog}>
        <AlertDialogContent className="cyber-card p-0 cyber-dialog max-w-md !fixed">
          <AlertDialogHeader className="p-4 border-b border-rose-500/30 bg-rose-500/10 flex flex-row items-center gap-2">
            <AlertTriangle className="w-5 h-5 text-rose-700 dark:text-rose-400" />
            <AlertDialogTitle className="text-lg font-bold uppercase tracking-wider text-rose-700 dark:text-rose-400">
              {translate("dashboard:permanentlyDeleteProject")}
            </AlertDialogTitle>
          </AlertDialogHeader>
          <AlertDialogDescription className="p-6 text-muted-foreground">
            {translate("dashboard:deleteProjectPrompt", { name: selectedProject?.name })}
            <br /><br />
            <div className="bg-rose-500/10 border border-rose-500/30 p-4 rounded">
              <p className="text-rose-700 dark:text-rose-400 font-bold mb-2 uppercase flex items-center">
                <AlertTriangle className="w-4 h-4 mr-2" />
                {translate("dashboard:thisActionCannotBeUndone")}
              </p>
              <ul className="list-disc list-inside text-rose-700 dark:text-rose-300/90 space-y-1 text-xs">
                <li>{translate("dashboard:projectDataWillBePermanentlyDeleted")}</li>
                <li>{translate("dashboard:relatedAuditTasksMayBeAffected")}</li>
                <li>{translate("dashboard:recoveryWillBeImpossible")}</li>
              </ul>
            </div>
          </AlertDialogDescription>
          <AlertDialogFooter className="p-4 border-t border-border flex gap-3">
            <AlertDialogCancel className="cyber-btn-outline">{translate("common:cancel")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleConfirmPermanentDelete}
              className="cyber-btn-primary bg-rose-600 hover:bg-rose-500 border-rose-500"
            >
              {translate("dashboard:confirmPermanentDeletion")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
