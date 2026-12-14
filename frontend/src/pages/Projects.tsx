/**
 * Projects Page
 * Cyberpunk Terminal Aesthetic
 */

import { uiLocale } from "@/i18n";
import { useTranslation } from "react-i18next";
import { sanitizeLogData } from "@/shared/utils/logRedaction";
import { useDebounce } from "@/shared/hooks/useDebounce";
import { useState, useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Progress } from "@/components/ui/progress";
import {
  Plus,
  Search,
  ChevronLeft,
  ChevronRight,
  GitBranch,
  Calendar,
  Users,
  Code,
  Shield,
  Activity,
  Upload,
  FileText,
  AlertCircle,
  Trash2,
  Edit,
  CheckCircle,
  Terminal,
  Github,
  Folder,
  ArrowUpRight,
  Key
} from "lucide-react";
import { api } from "@/shared/config/database";
import { validateZipFile } from "@/features/projects/services";
import { useAuth } from "@/shared/context/AuthContext";
import { getProjectCapabilities, getProjectRole, projectRoleLabels } from "@/shared/utils/permissions";
import type { Project, ProjectScope, CreateProjectForm } from "@/shared/types";
import { uploadZipFile, getZipFileInfo, type ZipFileMeta } from "@/shared/utils/zipStorage";
import { defaultRepositoryPlatform, isRepositoryProject, isZipProject, getSourceTypeBadge, repositoryUrlPlaceholder, withRepositoryUrl } from "@/shared/utils/projectUtils";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import CreateTaskDialog from "@/components/audit/CreateTaskDialog";
import TerminalProgressDialog from "@/components/audit/TerminalProgressDialog";
import { SUPPORTED_LANGUAGES, REPOSITORY_PLATFORMS } from "@/shared/constants";

const PAGE_SIZE = 24;

export default function Projects() {
  const { t: translate } = useTranslation();
  const repositoryUrlHint = (platform: CreateProjectForm["repository_type"]) => {
    if (platform === "gitblit") return translate("projects:gitblitRepositoryUrlHint");
    if (platform === "other") return translate("projects:forSshKeyAuthenticationUseAnSshUrlStarting");
    return translate("projects:forTokenAuthenticationUseAnHttpsUrl");
  };
  const { user, isAdmin } = useAuth();
  const [scope, setScope] = useState<ProjectScope>("all");
  const [projects, setProjects] = useState<Project[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [listStatus, setListStatus] = useState<"loading" | "ready" | "error">("loading");
  const [listVersion, setListVersion] = useState(0);
  const [searchTerm, setSearchTerm] = useState("");
  const [sourceType, setSourceType] = useState("all");
  const trimmedSearch = searchTerm.trim();
  const search = useDebounce(trimmedSearch, 275);
  const hasFilters = Boolean(search || sourceType !== "all");
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const ready = listStatus === "ready";
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [createTab, setCreateTab] = useState<"repository" | "upload">("repository");
  const [showCreateTaskDialog, setShowCreateTaskDialog] = useState(false);
  const [selectedProjectForTask, setSelectedProjectForTask] = useState<string>("");
  const [showTerminal, setShowTerminal] = useState(false);
  const [currentTaskId, setCurrentTaskId] = useState<string | null>(null);
  const currentTaskType = projects.find(project => project.id === selectedProjectForTask)?.source_type === "zip" ? "zip" : "repository";
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [projectToDelete, setProjectToDelete] = useState<Project | null>(null);
  const [showEditDialog, setShowEditDialog] = useState(false);
  const [projectToEdit, setProjectToEdit] = useState<Project | null>(null);
  const editCaps = getProjectCapabilities(projectToEdit, user);
  const [editForm, setEditForm] = useState<CreateProjectForm>({
    name: "",
    description: "",
    source_type: "repository",
    repository_url: "",
    repository_type: "github",
    default_branch: "main",
    programming_languages: []
  });
  const [createForm, setCreateForm] = useState<CreateProjectForm>({
    name: "",
    description: "",
    source_type: "repository",
    repository_url: "",
    default_branch: "main",
    programming_languages: []
  });
  const createPlatform = createForm.repository_type ?? defaultRepositoryPlatform(createForm.repository_url);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);

  // 编辑对话框中的ZIP文件状态
  const [editZipInfo, setEditZipInfo] = useState<ZipFileMeta | null>(null);
  const [editZipFile, setEditZipFile] = useState<File | null>(null);
  const [loadingEditZipInfo, setLoadingEditZipInfo] = useState(false);
  const editZipInputRef = useRef<HTMLInputElement>(null);

  // 将小写语言名转换为显示格式
  const formatLanguageName = (lang: string): string => {
    const nameMap: Record<string, string> = {
      'javascript': 'JavaScript',
      'typescript': 'TypeScript',
      'python': 'Python',
      'java': 'Java',
      'go': 'Go',
      'rust': 'Rust',
      'cpp': 'C++',
      'csharp': 'C#',
      'php': 'PHP',
      'ruby': 'Ruby',
      'swift': 'Swift',
      'kotlin': 'Kotlin'
    };
    return nameMap[lang] || lang.charAt(0).toUpperCase() + lang.slice(1);
  };

  const supportedLanguages = SUPPORTED_LANGUAGES.map(formatLanguageName);

  useEffect(() => {
    setListStatus("loading");
    if (search !== trimmedSearch) return;

    let ignore = false;
    api.getProjectsPage({
      skip: (page - 1) * PAGE_SIZE,
      limit: PAGE_SIZE,
      ...(isAdmin && { scope }),
      search: search || undefined,
      source_type: sourceType === "all" ? undefined : sourceType,
    }).then(({ items, total }) => {
      if (ignore) return;
      const lastPage = Math.max(1, Math.ceil(total / PAGE_SIZE));
      if (page > lastPage) {
        setPage(lastPage);
        return;
      }
      setProjects(items);
      setTotal(total);
      setListStatus("ready");
    }).catch(error => {
      if (ignore) return;
      console.error('Failed to load projects:', sanitizeLogData(error));
      setListStatus("error");
    });
    return () => { ignore = true; };
  }, [page, trimmedSearch, search, sourceType, listVersion, isAdmin, scope]);

  const refreshProjects = () => setListVersion(version => version + 1);

  const handleFastScanStarted = (taskId: string) => {
    setCurrentTaskId(taskId);
    setShowTerminal(true);
  };

  const handleCreateDialogOpenChange = (open: boolean) => {
    if (open) setCreateTab("repository");
    setShowCreateDialog(open);
  };

  const handleCreateProject = async () => {
    if (!createForm.name.trim()) {
      toast.error(translate("projects:projectNamePrompt"));
      return;
    }

    try {
      await api.createProject({
        ...createForm,
        repository_type: createPlatform,
      } as any);

      import('@/shared/utils/logger').then(({ logger }) => {
        logger.logUserAction('Create project', {
          projectName: createForm.name,
          repositoryType: createPlatform,
          languages: createForm.programming_languages,
        });
      });

      toast.success(translate("projects:projectCreated"));
      setShowCreateDialog(false);
      resetCreateForm();
      setPage(1);
      refreshProjects();
    } catch (error) {
      import('@/shared/utils/errorHandler').then(({ handleError }) => {
        handleError(error, translate("projects:couldNotCreateProject"));
      });
      const errorMessage = error instanceof Error ? error.message : translate("common:unknownError");
      toast.error(translate("projects:projectCreationError", { errorMessage }));
    }
  };

  const resetCreateForm = () => {
    setCreateForm({
      name: "",
      description: "",
      source_type: "repository",
      repository_url: "",
      default_branch: "main",
      programming_languages: []
    });
    setSelectedFile(null);
    if (fileInputRef.current) {
      fileInputRef.current.value = '';
    }
  };

  const handleFileSelect = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;

    const validation = validateZipFile(file);
    if (!validation.valid) {
      toast.error(validation.error);
      return;
    }

    setSelectedFile(file);
    event.target.value = '';
  };

  const handleUploadAndCreate = async () => {
    if (!selectedFile) {
      toast.error(translate("projects:selectAZipFileFirst"));
      return;
    }

    if (!createForm.name.trim()) {
      toast.error(translate("projects:enterAProjectNameFirst"));
      return;
    }

    try {
      setUploading(true);
      setUploadProgress(0);

      const progressInterval = setInterval(() => {
        setUploadProgress(prev => {
          if (prev >= 100) {
            clearInterval(progressInterval);
            return 100;
          }
          return prev + 20;
        });
      }, 100);

      const project = await api.createProject({
        ...createForm,
        source_type: "zip",
        repository_type: "other",
        repository_url: undefined
      } as any);

      try {
        await uploadZipFile(project.id, selectedFile);
      } catch (error) {
        console.error('Could not save ZIP file:', sanitizeLogData(error));
      }

      clearInterval(progressInterval);
      setUploadProgress(100);

      import('@/shared/utils/logger').then(({ logger }) => {
        logger.logUserAction('Create project from ZIP', {
          projectName: project.name,
          fileName: selectedFile.name,
          fileSize: selectedFile.size,
        });
      });

      setShowCreateDialog(false);
      resetCreateForm();
      setPage(1);
      refreshProjects();

      toast.success(translate("projects:namedProjectCreated", { name: project.name }), {
        description: translate("projects:zipSavedTheProjectIsReadyToAudit"),
        duration: 4000
      });

    } catch (error: any) {
      import('@/shared/utils/errorHandler').then(({ handleError }) => {
        handleError(error, translate("projects:couldNotUploadZip"));
      });
      const errorMessage = error?.message || translate("common:unknownError");
      toast.error(translate("projects:uploadFailed", { errorMessage }));
    } finally {
      setUploading(false);
      setUploadProgress(0);
    }
  };

  const getRepositoryIcon = (type?: string) => {
    switch (type) {
      case 'github': return <Github className="w-5 h-5" />;
      case 'gitlab': return <GitBranch className="w-5 h-5 text-orange-500" />;
      case 'gitea': return <GitBranch className="w-5 h-5 text-green-600" />;
      case 'bitbucket': return <GitBranch className="w-5 h-5 text-blue-600" />;
      case 'gitblit': return <GitBranch className="w-5 h-5 text-sky-600" />;
      case 'other': return <Key className="w-5 h-5 text-cyan-500" />;
      default: return <Folder className="w-5 h-5 text-muted-foreground" />;
    }
  };

  const formatDate = (dateString: string) => {
    return new Date(dateString).toLocaleDateString(uiLocale());
  };

  const handleCreateTask = (projectId: string) => {
    setSelectedProjectForTask(projectId);
    setShowCreateTaskDialog(true);
  };

  const handleEditClick = async (project: Project) => {
    setProjectToEdit(project);
    setEditForm({
      name: project.name,
      description: project.description || "",
      source_type: project.source_type || "repository",
      repository_url: project.repository_url || "",
      repository_type: project.repository_type || "github",
      default_branch: project.default_branch || "main",
      programming_languages: project.programming_languages ? JSON.parse(project.programming_languages) : []
    });
    setEditZipFile(null);
    setEditZipInfo(null);
    setShowEditDialog(true);

    if (project.source_type === 'zip') {
      setLoadingEditZipInfo(true);
      try {
        const zipInfo = await getZipFileInfo(project.id);
        setEditZipInfo(zipInfo);
      } catch (error) {
        console.error('Could not load ZIP details:', sanitizeLogData(error));
      } finally {
        setLoadingEditZipInfo(false);
      }
    }
  };

  const handleSaveEdit = async () => {
    if (!projectToEdit || !editCaps.can_edit) return;

    if (!editForm.name.trim()) {
      toast.error(translate("projects:enterAProjectName"));
      return;
    }

    try {
      await api.updateProject(projectToEdit.id, editForm);

      if (editCaps.can_manage_source && editZipFile && editForm.source_type === 'zip') {
        const result = await uploadZipFile(projectToEdit.id, editZipFile);
        if (result.success) {
          toast.success(translate("projects:zipUpdated", { original_filename: result.original_filename }));
        } else {
          toast.error(translate("projects:zipUploadFailed", { message: result.message }));
        }
      }

      toast.success(translate("projects:projectUpdated", { name: editForm.name }));
      setShowEditDialog(false);
      setProjectToEdit(null);
      setEditZipFile(null);
      setEditZipInfo(null);
      refreshProjects();
    } catch (error) {
      console.error('Failed to update project:', sanitizeLogData(error));
      toast.error(translate("projects:couldNotUpdateProject"));
    }
  };

  const handleToggleLanguage = (lang: string) => {
    const currentLanguages = editForm.programming_languages || [];
    const newLanguages = currentLanguages.includes(lang)
      ? currentLanguages.filter(l => l !== lang)
      : [...currentLanguages, lang];

    setEditForm({ ...editForm, programming_languages: newLanguages });
  };

  const handleDeleteClick = (project: Project) => {
    setProjectToDelete(project);
    setShowDeleteDialog(true);
  };

  const handleConfirmDelete = async () => {
    if (!projectToDelete) return;

    try {
      await api.deleteProject(projectToDelete.id);

      import('@/shared/utils/logger').then(({ logger }) => {
        logger.logUserAction('Delete project', {
          projectId: projectToDelete.id,
          projectName: projectToDelete.name,
        });
      });

      toast.success(translate("projects:projectMovedToTheRecycleBin", { name: projectToDelete.name }), {
        description: translate("projects:restoreThisProjectFromTheRecycleBin"),
        duration: 4000
      });
      setShowDeleteDialog(false);
      setProjectToDelete(null);
      refreshProjects();
    } catch (error) {
      import('@/shared/utils/errorHandler').then(({ handleError }) => {
        handleError(error, translate("projects:couldNotDeleteProject"));
      });
      const errorMessage = error instanceof Error ? error.message : translate("common:unknownError");
      toast.error(translate("projects:projectDeletionError", { errorMessage }));
    }
  };

  const handleTaskCreated = () => {
    toast.success(translate("projects:auditTaskCreated"), {
      description: translate("projects:auditsUsuallyTakeAtLeastAMinuteDependingOn"),
      duration: 5000
    });
  };

  return (
    <div className="space-y-6 p-6 cyber-bg-elevated min-h-screen font-mono relative">
      {/* Grid background */}
      <div className="absolute inset-0 cyber-grid-subtle pointer-events-none" />

      {/* 创建项目对话框 */}
      <Dialog open={showCreateDialog} onOpenChange={handleCreateDialogOpenChange}>
        <DialogTrigger asChild className="hidden">
          <Button className="cyber-btn-primary">
            <Plus className="w-5 h-5 mr-2" />
            {translate("projects:initializeProject")}
          </Button>
        </DialogTrigger>
        <DialogContent className="!w-[min(90vw,700px)] !max-w-none max-h-[85vh] flex flex-col p-0 gap-0 cyber-dialog border border-border rounded-lg">
          {/* Terminal Header */}
          <div className="flex items-center gap-2 px-4 py-3 cyber-bg-elevated border-b border-border flex-shrink-0">
            <div className="flex items-center gap-1.5">
              <div className="w-3 h-3 rounded-full bg-red-500/80" />
              <div className="w-3 h-3 rounded-full bg-yellow-500/80" />
              <div className="w-3 h-3 rounded-full bg-green-500/80" />
            </div>
            <span className="ml-2 font-mono text-xs text-muted-foreground tracking-wider">
              new_project@deepaudit
            </span>
          </div>

          <DialogHeader className="px-6 pt-4 flex-shrink-0">
            <DialogTitle className="font-mono text-lg uppercase tracking-wider flex items-center gap-2 text-foreground">
              <Terminal className="w-5 h-5 text-primary" />
              {translate("projects:initializeNewProject")}
            </DialogTitle>
          </DialogHeader>

          <Tabs
            value={createTab}
            onValueChange={value => setCreateTab(value === "upload" ? "upload" : "repository")}
            className="flex-1 min-h-0 gap-0"
          >
            <div className="shrink-0 px-6 pt-4">
              <TabsList className="flex w-full bg-muted border border-border p-1 h-auto gap-1 rounded">
                <TabsTrigger
                  value="repository"
                  disabled={uploading}
                  className="flex-1 data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase py-2 text-muted-foreground transition-all rounded-sm"
                >
                  <GitBranch className="w-4 h-4 mr-2" />
                  {translate("projects:gitRepository")}
                </TabsTrigger>
                <TabsTrigger
                  value="upload"
                  className="flex-1 data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase py-2 text-muted-foreground transition-all rounded-sm"
                >
                  <Upload className="w-4 h-4 mr-2" />
                  {translate("projects:uploadSource")}
                </TabsTrigger>
              </TabsList>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto px-6 py-5">
              <TabsContent value="repository" className="data-[state=active]:flex flex-col gap-5">
                <div className="grid grid-cols-2 gap-5">
                  <div className="space-y-1.5">
                    <Label htmlFor="name" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:projectName")}</Label>
                    <Input
                      id="name"
                      value={createForm.name}
                      onChange={(e) => setCreateForm({ ...createForm, name: e.target.value })}
                      placeholder={translate("projects:enterProjectName")}
                      className="cyber-input"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="repository_type" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("common:repositoryPlatform")}</Label>
                    <Select
                      value={createPlatform}
                      onValueChange={(value: any) => setCreateForm({ ...createForm, repository_type: value })}
                    >
                      <SelectTrigger id="repository_type" className="cyber-input">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent className="cyber-dialog border-border">
                        {REPOSITORY_PLATFORMS.map((platform) => (
                          <SelectItem key={platform.value} value={platform.value}>
                            {platform.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="description" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("common:description")}</Label>
                  <Textarea
                    id="description"
                    value={createForm.description}
                    onChange={(e) => setCreateForm({ ...createForm, description: e.target.value })}
                    placeholder={translate("projects:projectDescription")}
                    rows={3}
                    className="cyber-input min-h-[80px]"
                  />
                </div>

                <div className="grid grid-cols-2 gap-5">
                  <div className="space-y-1.5">
                    <Label htmlFor="repository_url" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:repositoryUrl")}</Label>
                    <Input
                      id="repository_url"
                      value={createForm.repository_url}
                      onChange={(e) => setCreateForm({ ...createForm, repository_url: e.target.value })}
                      placeholder={repositoryUrlPlaceholder(createPlatform)}
                      className="cyber-input"
                    />
                    <p className="text-xs text-muted-foreground font-mono">
                      {repositoryUrlHint(createPlatform)}
                    </p>
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="default_branch" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("common:defaultBranch")}</Label>
                    <Input
                      id="default_branch"
                      value={createForm.default_branch}
                      onChange={(e) => setCreateForm({ ...createForm, default_branch: e.target.value })}
                      placeholder="main"
                      className="cyber-input"
                    />
                  </div>
                </div>

                <div className="space-y-2">
                  <Label className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:technologyStack")}</Label>
                  <div className="flex flex-wrap gap-2">
                    {supportedLanguages.map((lang) => (
                      <label key={lang} className={`flex items-center space-x-2 px-3 py-1.5 border cursor-pointer transition-all rounded ${createForm.programming_languages.includes(lang)
                        ? 'border-primary bg-primary/10 text-primary'
                        : 'border-border hover:border-border text-muted-foreground'
                        }`}>
                        <input
                          type="checkbox"
                          checked={createForm.programming_languages.includes(lang)}
                          onChange={(e) => {
                            if (e.target.checked) {
                              setCreateForm({
                                ...createForm,
                                programming_languages: [...createForm.programming_languages, lang]
                              });
                            } else {
                              setCreateForm({
                                ...createForm,
                                programming_languages: createForm.programming_languages.filter(l => l !== lang)
                              });
                            }
                          }}
                          className="rounded border border-border w-3.5 h-3.5 text-primary focus:ring-0 bg-transparent"
                        />
                        <span className="text-xs font-mono font-bold uppercase">{lang}</span>
                      </label>
                    ))}
                  </div>
                </div>
              </TabsContent>

              <TabsContent value="upload" className="data-[state=active]:flex flex-col gap-5">
                <div className="space-y-1.5">
                  <Label htmlFor="upload-name" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:projectName")}</Label>
                  <Input
                    id="upload-name"
                    value={createForm.name}
                    onChange={(e) => setCreateForm({ ...createForm, name: e.target.value })}
                    placeholder={translate("projects:enterProjectName")}
                    className="cyber-input"
                  />
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="upload-description" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("common:description")}</Label>
                  <Textarea
                    id="upload-description"
                    value={createForm.description}
                    onChange={(e) => setCreateForm({ ...createForm, description: e.target.value })}
                    placeholder={translate("projects:projectDescription")}
                    rows={3}
                    className="cyber-input min-h-[80px]"
                  />
                </div>

                <div className="space-y-2">
                  <Label className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:technologyStack")}</Label>
                  <div className="flex flex-wrap gap-2">
                    {supportedLanguages.map((lang) => (
                      <label key={lang} className={`flex items-center space-x-2 px-3 py-1.5 border cursor-pointer transition-all rounded ${createForm.programming_languages.includes(lang)
                        ? 'border-primary bg-primary/10 text-primary'
                        : 'border-border hover:border-border text-muted-foreground'
                        }`}>
                        <input
                          type="checkbox"
                          checked={createForm.programming_languages.includes(lang)}
                          onChange={(e) => {
                            if (e.target.checked) {
                              setCreateForm({
                                ...createForm,
                                programming_languages: [...createForm.programming_languages, lang]
                              });
                            } else {
                              setCreateForm({
                                ...createForm,
                                programming_languages: createForm.programming_languages.filter(l => l !== lang)
                              });
                            }
                          }}
                          className="rounded border border-border w-3.5 h-3.5 text-primary focus:ring-0 bg-transparent"
                        />
                        <span className="text-xs font-mono font-bold uppercase">{lang}</span>
                      </label>
                    ))}
                  </div>
                </div>

                <div className="space-y-4">
                  <Label className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:sourceCode")}</Label>

                  {!selectedFile ? (
                    <div
                      className="border border-dashed border-border bg-muted/50 rounded p-6 text-center hover:bg-muted hover:border-border transition-colors cursor-pointer group"
                      onClick={() => fileInputRef.current?.click()}
                    >
                      <Upload className="w-10 h-10 text-muted-foreground mx-auto mb-3 group-hover:text-primary transition-colors" />
                      <h3 className="text-base font-bold text-foreground uppercase mb-1">{translate("projects:uploadZipArchive")}</h3>
                      <p className="text-xs font-mono text-muted-foreground mb-3">
                        {translate("projects:maximum500MbFormatZip")}
                      </p>
                      <input
                        ref={fileInputRef}
                        type="file"
                        accept=".zip"
                        onChange={handleFileSelect}
                        className="hidden"
                        disabled={uploading}
                      />
                      <Button
                        type="button"
                        variant="outline"
                        className="cyber-btn-outline h-8 text-xs"
                        disabled={uploading || !createForm.name.trim()}
                        onClick={(e) => {
                          e.stopPropagation();
                          fileInputRef.current?.click();
                        }}
                      >
                        <FileText className="w-3 h-3 mr-2" />
                        {translate("common:selectFiles")}
                      </Button>
                    </div>
                  ) : (
                    <div className="border border-border bg-muted/50 p-4 flex items-center justify-between rounded">
                      <div className="flex items-center space-x-3 overflow-hidden">
                        <div className="w-10 h-10 bg-muted border border-border rounded flex items-center justify-center flex-shrink-0">
                          <FileText className="w-5 h-5 text-primary" />
                        </div>
                        <div className="min-w-0">
                          <p className="font-mono font-bold text-sm text-foreground truncate">{selectedFile.name}</p>
                          <p className="font-mono text-xs text-muted-foreground">{(selectedFile.size / 1024 / 1024).toFixed(2)} MB</p>
                        </div>
                      </div>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => setSelectedFile(null)}
                        disabled={uploading}
                        className="hover:bg-rose-500/10 hover:text-rose-600 dark:hover:text-rose-400"
                      >
                        <Trash2 className="w-4 h-4" />
                      </Button>
                    </div>
                  )}

                  {uploading && (
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs font-mono text-muted-foreground">
                        <span>{translate("projects:uploadingAndAnalyzing")}</span>
                        <span className="text-primary">{uploadProgress}%</span>
                      </div>
                      <Progress value={uploadProgress} className="h-2 bg-muted [&>div]:bg-primary" />
                    </div>
                  )}

                  <div className="bg-amber-500/10 border border-amber-500/30 p-3 rounded">
                    <div className="flex items-start space-x-3">
                      <AlertCircle className="w-4 h-4 text-amber-700 dark:text-amber-400 mt-0.5" />
                      <div className="text-xs font-mono text-amber-800 dark:text-amber-300">
                        <p className="font-bold mb-1 uppercase">{translate("projects:uploadChecklist")}</p>
                        <ul className="space-y-0.5 list-disc list-inside text-amber-700 dark:text-amber-400/90">
                          <li>{translate("projects:includeTheCompleteProjectSource")}</li>
                          <li>{translate("projects:removeDependencyDirectoriesSuchAsNodeModules")}</li>
                          <li>{translate("projects:includeRequiredConfigurationFiles")}</li>
                        </ul>
                      </div>
                    </div>
                  </div>
                </div>
              </TabsContent>
            </div>
          </Tabs>

          <div className="sticky bottom-0 shrink-0 border-t border-border px-6 py-4 flex justify-end gap-3 cyber-bg-elevated">
            <Button variant="outline" onClick={() => setShowCreateDialog(false)} disabled={uploading} className="cyber-btn-outline">
              {translate("common:cancel")}
            </Button>
            <Button
              onClick={createTab === "upload" ? handleUploadAndCreate : handleCreateProject}
              disabled={uploading || (createTab === "upload" && !selectedFile)}
              className="cyber-btn-primary"
            >
              {uploading ? translate("projects:uploading") : translate("projects:createProject")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      {/* Stats Section */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 relative z-10">
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate(hasFilters ? "projects:matchingProjects" : "projects:totalProjects")}</p>
              <p className="stat-value">{ready ? total : "—"}</p>
            </div>
            <div className="stat-icon text-primary">
              <Code className="w-6 h-6" />
            </div>
          </div>
        </div>

        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("common:activeProjects")}</p>
              <p className="stat-value">{ready ? total : "—"}</p>
            </div>
            <div className="stat-icon text-emerald-700 dark:text-emerald-400">
              <Activity className="w-6 h-6" />
            </div>
          </div>
        </div>

        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("projects:repositoriesOnPage")}</p>
              <p className="stat-value">{ready ? projects.filter(isRepositoryProject).length : "—"}</p>
            </div>
            <div className="stat-icon text-sky-700 dark:text-sky-400">
              <GitBranch className="w-6 h-6" />
            </div>
          </div>
        </div>

        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("projects:zipUploadsOnPage")}</p>
              <p className="stat-value">{ready ? projects.filter(isZipProject).length : "—"}</p>
            </div>
            <div className="stat-icon text-amber-700 dark:text-amber-400">
              <Upload className="w-6 h-6" />
            </div>
          </div>
        </div>
      </div>

      {/* Search and Filter */}
      <div className="cyber-card p-4 flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center relative z-10">
        {isAdmin && (
          <div className="flex gap-1 rounded-lg border border-border bg-muted p-1">
            {(["all", "mine"] as const).map(value => (
              <Button key={value} size="sm" variant="ghost" aria-pressed={scope === value}
                className="h-8 flex-1 rounded px-3 text-xs motion-reduce:transition-none aria-pressed:bg-primary aria-pressed:text-primary-foreground"
                onClick={() => { setScope(value); setPage(1); }}>
                {translate(value === "all" ? "projects:allProjects" : "projects:myProjects")}
              </Button>
            ))}
          </div>
        )}
        <div className="min-w-48 flex-1 relative">
          <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 text-muted-foreground w-4 h-4 z-10" />
          <Input
            aria-label={translate("common:searchProjects")}
            placeholder={translate("common:searchProjects")}
            value={searchTerm}
            onChange={(e) => {
              setSearchTerm(e.target.value);
              setPage(1);
            }}
            className="cyber-input !pl-10"
          />
        </div>
        <Select value={sourceType} onValueChange={value => {
          setSourceType(value);
          setPage(1);
        }}>
          <SelectTrigger aria-label={translate("projects:projectSource")} className="cyber-input sm:w-48">
            <SelectValue />
          </SelectTrigger>
          <SelectContent className="cyber-dialog border-border">
            <SelectItem value="all">{translate("projects:allSources")}</SelectItem>
            <SelectItem value="repository">{translate("common:remoteRepository")}</SelectItem>
            <SelectItem value="zip">{translate("common:zipUpload")}</SelectItem>
          </SelectContent>
        </Select>
        <Button className="cyber-btn-primary h-10" onClick={() => handleCreateDialogOpenChange(true)}>
          <Plus className="w-4 h-4 mr-2" />
          {translate("projects:newProject")}
        </Button>
      </div>

      {/* Project List */}
      <div aria-busy={listStatus === "loading"} className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 relative z-10">
        {listStatus === "loading" ? (
          <div role="status" className="col-span-full py-16 text-center space-y-4">
            <div className="loading-spinner mx-auto" />
            <p className="text-muted-foreground text-sm">{translate("projects:loadingProjectData")}</p>
          </div>
        ) : listStatus === "error" ? (
          <div className="col-span-full cyber-card p-8 text-center space-y-4">
            <p role="alert">{translate("common:couldNotLoadProjects")}</p>
            <Button variant="outline" className="cyber-btn-outline" onClick={refreshProjects}>{translate("common:retry")}</Button>
          </div>
        ) : projects.length > 0 ? (
          projects.map((project) => {
            const caps = getProjectCapabilities(project, user);
            const role = getProjectRole(project, user);
            return <div key={project.id} className="cyber-card flex flex-col h-full group">
              {/* Card Header */}
              <div className="p-4 border-b border-border bg-muted/50 flex justify-between items-start">
                <div className="flex items-center space-x-3">
                  <div className="w-10 h-10 border border-border bg-muted rounded flex items-center justify-center text-muted-foreground">
                    {getRepositoryIcon(project.repository_type)}
                  </div>
                  <div>
                    <h3 className="font-bold text-base text-foreground group-hover:text-primary transition-colors">
                      <Link to={`/projects/${project.id}`}>
                        {project.name}
                      </Link>
                    </h3>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      <Badge className={`cyber-badge ${project.is_active ? 'cyber-badge-success' : 'cyber-badge-muted'}`}>
                        {project.is_active ? translate("common:activeStatus") : translate("common:pausedStatus")}
                      </Badge>
                      <Badge className={`cyber-badge ${isRepositoryProject(project) ? 'cyber-badge-info' : 'cyber-badge-warning'}`}>
                        {getSourceTypeBadge(project.source_type)}
                      </Badge>
                      {role && <Badge className="cyber-badge-primary px-2 py-1 text-xs">{translate(projectRoleLabels[role])}</Badge>}
                    </div>
                  </div>
                </div>
              </div>

              {/* Card Body */}
              <div className="p-4 flex-1 space-y-3">
                {project.description && (
                  <p className="text-sm text-muted-foreground font-mono line-clamp-2 border-l-2 border-border pl-2">
                    {project.description}
                  </p>
                )}

                <div className="space-y-2">
                  {project.repository_url && (
                    <div className="flex items-center text-xs font-mono text-muted-foreground bg-muted p-2 border border-border rounded">
                      <GitBranch className="w-3 h-3 mr-2 flex-shrink-0 text-muted-foreground" />
                      <a
                        href={project.repository_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="hover:text-primary transition-colors truncate"
                      >
                        {project.repository_url.replace('https://', '')}
                      </a>
                    </div>
                  )}

                  <div className="flex justify-between items-center text-xs font-mono text-muted-foreground">
                    <span className="flex items-center"><Calendar className="w-3 h-3 mr-1" /> {formatDate(project.created_at)}</span>
                    {project.owner_id !== user?.id && (
                      <span className="ml-3 flex min-w-0 items-center gap-1" title={translate("projects:owner")}>
                        <Users className="size-3 shrink-0" />
                        <span className="truncate">{project.owner?.full_name || project.owner?.email || project.owner_id}</span>
                      </span>
                    )}
                  </div>
                </div>

                {project.programming_languages && (
                  <div className="flex flex-wrap gap-1">
                    {JSON.parse(project.programming_languages).slice(0, 4).map((lang: string) => (
                      <span key={lang} className="text-xs font-mono font-bold border border-primary/30 px-1.5 py-0.5 bg-primary/10 text-primary rounded">
                        {lang.toUpperCase()}
                      </span>
                    ))}
                    {JSON.parse(project.programming_languages).length > 4 && (
                      <span className="text-xs font-mono font-bold border border-border px-1.5 py-0.5 bg-muted text-muted-foreground rounded">
                        +{JSON.parse(project.programming_languages).length - 4}
                      </span>
                    )}
                  </div>
                )}
              </div>

              {/* Card Footer */}
              <div className="flex flex-wrap gap-2 border-t border-border bg-muted/50 p-4">
                <Button asChild variant="outline" className="w-full cyber-btn-outline h-8 text-xs">
                  <Link to={`/projects/${project.id}`}>
                    <Code className="w-3 h-3 mr-2" />
                    {translate("common:viewDetails")}
                    <ArrowUpRight className="w-3 h-3 ml-auto" />
                  </Link>
                </Button>
                {caps.can_scan && (
                  <Button size="sm" className="cyber-btn-primary h-8 flex-1 text-xs" onClick={() => handleCreateTask(project.id)}>
                    <Shield className="w-3 h-3 mr-2" />
                    {translate("projects:audit")}
                  </Button>
                )}
                {caps.can_edit && (
                  <Button size="sm" variant="outline" aria-label={translate("projects:editProjectSettings")} className="cyber-btn-ghost h-8 w-12 px-0" onClick={() => handleEditClick(project)}>
                    <Edit className="w-3 h-3" />
                  </Button>
                )}
                {caps.can_delete && (
                  <Button size="sm" variant="outline" aria-label={translate("projects:moveProjectToRecycleBin", { name: project.name })} className="cyber-btn-ghost h-8 w-12 px-0 hover:bg-rose-500/10 hover:text-rose-600 dark:hover:text-rose-400 hover:border-rose-500/30" onClick={() => handleDeleteClick(project)}>
                    <Trash2 className="w-3 h-3" />
                  </Button>
                )}
              </div>
            </div>;
          })
        ) : (
          <div className="col-span-full">
            <div className="cyber-card p-16 text-center border-dashed">
              <Code className="w-16 h-16 text-muted-foreground mx-auto mb-4" />
              <h3 className="text-xl font-bold text-foreground mb-2">
                {hasFilters ? translate("projects:noMatches") : translate("projects:noProjectsYet")}
              </h3>
              <p className="text-muted-foreground font-mono mb-6">
                {hasFilters ? translate("audit:tryChangingYourSearchOrFilters") : translate("projects:initializeYourFirstProjectToGetStarted")}
              </p>
              {!hasFilters && (
                <Button onClick={() => handleCreateDialogOpenChange(true)} className="cyber-btn-primary">
                  <Plus className="w-4 h-4 mr-2" />
                  {translate("projects:initializeProject")}
                </Button>
              )}
            </div>
          </div>
        )}
      </div>

      {totalPages > 1 && (
        <nav aria-label={translate("common:uiPagination")} className="relative z-10 flex flex-wrap items-center justify-center gap-3">
          <Button variant="outline" size="sm" className="cyber-btn-outline" disabled={!ready || page === 1} onClick={() => setPage(page - 1)}>
            <ChevronLeft /> {translate("common:uiPrevious")}
          </Button>
          <span aria-live="polite" className="text-sm tabular-nums text-muted-foreground">
            {translate("projects:pageIndicator", { page, totalPages })}
          </span>
          <Button variant="outline" size="sm" className="cyber-btn-outline" disabled={!ready || page === totalPages} onClick={() => setPage(page + 1)}>
            {translate("common:uiNext")} <ChevronRight />
          </Button>
        </nav>
      )}

      {/* Create Task Dialog */}
      <CreateTaskDialog
        open={showCreateTaskDialog}
        onOpenChange={setShowCreateTaskDialog}
        onTaskCreated={handleTaskCreated}
        onFastScanStarted={handleFastScanStarted}
        preselectedProjectId={selectedProjectForTask}
      />

      {/* Terminal Progress Dialog for Fast Scan */}
      <TerminalProgressDialog
        open={showTerminal}
        onOpenChange={setShowTerminal}
        taskId={currentTaskId}
        taskType={currentTaskType}
      />

      {/* Edit Dialog */}
      <Dialog open={showEditDialog} onOpenChange={setShowEditDialog}>
        <DialogContent className="!w-[min(90vw,700px)] !max-w-none max-h-[85vh] flex flex-col p-0 gap-0 cyber-dialog border border-border rounded-lg">
          {/* Terminal Header */}
          <div className="flex items-center gap-2 px-4 py-3 cyber-bg-elevated border-b border-border flex-shrink-0">
            <div className="flex items-center gap-1.5">
              <div className="w-3 h-3 rounded-full bg-red-500/80" />
              <div className="w-3 h-3 rounded-full bg-yellow-500/80" />
              <div className="w-3 h-3 rounded-full bg-green-500/80" />
            </div>
            <span className="ml-2 font-mono text-xs text-muted-foreground tracking-wider">
              edit_project@deepaudit
            </span>
          </div>

          <DialogHeader className="px-6 pt-4 flex-shrink-0">
            <DialogTitle className="font-mono text-lg uppercase tracking-wider flex items-center gap-2 text-foreground">
              <Edit className="w-5 h-5 text-primary" />
              {translate("projects:editProjectSettings")}
              {projectToEdit && (
                <Badge className={`ml-2 ${editForm.source_type === 'repository' ? 'cyber-badge-info' : 'cyber-badge-warning'}`}>
                  {editForm.source_type === 'repository' ? translate("common:remoteRepository") : translate("common:zipUpload")}
                </Badge>
              )}
            </DialogTitle>
          </DialogHeader>

          <div className="flex-1 min-h-0 overflow-y-auto p-6 space-y-6">
            {/* 基本信息 */}
            <div className="space-y-4">
              <h3 className="font-mono font-bold uppercase text-sm text-muted-foreground border-b border-border pb-2">{translate("common:profileDetails")}</h3>
              <div>
                <Label htmlFor="edit-name" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:projectName")}</Label>
                <Input
                  id="edit-name"
                  value={editForm.name}
                  onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                  className="cyber-input mt-1"
                />
              </div>
              <div>
                <Label htmlFor="edit-description" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("common:description")}</Label>
                <Textarea
                  id="edit-description"
                  value={editForm.description}
                  onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                  rows={3}
                  className="cyber-input mt-1"
                />
              </div>
            </div>

            {/* 仓库信息 - 仅远程仓库类型显示 */}
            {editForm.source_type === 'repository' && (
              <div className="space-y-4">
                <h3 className="font-mono font-bold uppercase text-sm text-muted-foreground border-b border-border pb-2 flex items-center gap-2">
                  <GitBranch className="w-4 h-4" />
                  {translate("projects:repositoryDetails")}
                </h3>

                <div>
                  <Label htmlFor="edit-repo-url" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("projects:repositoryUrl")}</Label>
                  <Input
                    id="edit-repo-url"
                    value={editForm.repository_url}
                    onChange={(e) => setEditForm(withRepositoryUrl(editForm, e.target.value))}
                    placeholder={repositoryUrlPlaceholder(editForm.repository_type)}
                    className="cyber-input mt-1"
                  />
                  <p className="text-xs text-muted-foreground font-mono mt-1">
                    {repositoryUrlHint(editForm.repository_type)}
                  </p>
                </div>

                <div className="grid grid-cols-2 gap-4">
                  <div>
                    <Label htmlFor="edit-repo-type" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("common:repositoryPlatform")}</Label>
                    <Select
                      value={editForm.repository_type}
                      onValueChange={(value: any) => setEditForm({ ...editForm, repository_type: value })}
                    >
                      <SelectTrigger id="edit-repo-type" className="cyber-input mt-1">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent className="cyber-dialog border-border">
                        {REPOSITORY_PLATFORMS.map((platform) => (
                          <SelectItem key={platform.value} value={platform.value}>
                            {platform.label}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div>
                    <Label htmlFor="edit-default-branch" className="font-mono font-bold uppercase text-xs text-muted-foreground">{translate("common:defaultBranch")}</Label>
                    <Input
                      id="edit-default-branch"
                      value={editForm.default_branch}
                      onChange={(e) => setEditForm({ ...editForm, default_branch: e.target.value })}
                      placeholder="main"
                      className="cyber-input mt-1"
                    />
                  </div>
                </div>
              </div>
            )}

            {/* ZIP项目文件管理 */}
            {editForm.source_type === 'zip' && editCaps.can_manage_source && (
              <div className="space-y-4">
                <h3 className="font-mono font-bold uppercase text-sm text-muted-foreground border-b border-border pb-2 flex items-center gap-2">
                  <Upload className="w-4 h-4" />
                  {translate("projects:manageZipFile")}
                </h3>

                {loadingEditZipInfo ? (
                  <div className="flex items-center space-x-3 p-4 bg-sky-500/10 border border-sky-500/30 rounded">
                    <div className="loading-spinner w-5 h-5"></div>
                    <p className="text-sm text-sky-700 dark:text-sky-400 font-bold font-mono">{translate("projects:loadingZipDetails")}</p>
                  </div>
                ) : editZipInfo?.has_file ? (
                  <div className="bg-emerald-500/10 border border-emerald-500/30 p-4 rounded">
                    <div className="flex items-start space-x-3">
                      <FileText className="w-5 h-5 text-emerald-700 dark:text-emerald-400 mt-0.5" />
                      <div className="flex-1 text-sm font-mono">
                        <p className="font-bold text-emerald-800 dark:text-emerald-300 mb-1 uppercase">{translate("projects:storedZipFile")}</p>
                        <p className="text-emerald-700 dark:text-emerald-400/90 text-xs">
                          {translate("projects:filename")} {editZipInfo.original_filename}
                          {editZipInfo.file_size && (
                            <> ({editZipInfo.file_size >= 1024 * 1024
                              ? `${(editZipInfo.file_size / 1024 / 1024).toFixed(2)} MB`
                              : `${(editZipInfo.file_size / 1024).toFixed(2)} KB`
                            })</>
                          )}
                        </p>
                        {editZipInfo.uploaded_at && (
                          <p className="text-emerald-700 dark:text-emerald-400/90 text-xs mt-0.5">
                            {translate("projects:uploaded")} {new Date(editZipInfo.uploaded_at).toLocaleString(uiLocale())}
                          </p>
                        )}
                      </div>
                    </div>
                  </div>
                ) : (
                  <div className="bg-amber-500/10 border border-amber-500/30 p-4 rounded">
                    <div className="flex items-start space-x-3">
                      <AlertCircle className="w-5 h-5 text-amber-700 dark:text-amber-400 mt-0.5" />
                      <div className="text-sm font-mono">
                        <p className="font-bold text-amber-800 dark:text-amber-300 mb-1 uppercase">{translate("projects:noZipFileYet")}</p>
                        <p className="text-amber-700 dark:text-amber-400/90 text-xs">
                          {translate("projects:uploadAZipFileToAuditThisProject")}
                        </p>
                      </div>
                    </div>
                  </div>
                )}

                {/* 上传新文件 */}
                <div className="space-y-2">
                  <Label className="font-mono font-bold uppercase text-xs text-muted-foreground">
                    {editZipInfo?.has_file ? translate("projects:updateZip") : translate("projects:uploadZip")}
                  </Label>
                  <input
                    ref={editZipInputRef}
                    type="file"
                    accept=".zip"
                    className="hidden"
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file) {
                        const validation = validateZipFile(file);
                        if (!validation.valid) {
                          toast.error(validation.error || translate("common:invalidFile"));
                          e.target.value = '';
                          return;
                        }
                        setEditZipFile(file);
                        toast.success(translate("projects:selectedFile", { name: file.name }));
                      }
                    }}
                  />

                  {editZipFile ? (
                    <div className="flex items-center justify-between p-3 bg-sky-500/10 border border-sky-500/30 rounded">
                      <div className="flex items-center space-x-2">
                        <FileText className="w-4 h-4 text-sky-700 dark:text-sky-400" />
                        <span className="text-sm font-mono font-bold text-sky-800 dark:text-sky-300">{editZipFile.name}</span>
                        <span className="text-xs text-muted-foreground">
                          ({(editZipFile.size / 1024 / 1024).toFixed(2)} MB)
                        </span>
                      </div>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => setEditZipFile(null)}
                        className="cyber-btn-ghost h-7 text-xs"
                      >
                        {translate("common:cancel")}
                      </Button>
                    </div>
                  ) : (
                    <Button
                      variant="outline"
                      onClick={() => editZipInputRef.current?.click()}
                      className="cyber-btn-outline w-full"
                    >
                      <Upload className="w-4 h-4 mr-2" />
                      {editZipInfo?.has_file ? translate("projects:selectReplacementFile") : translate("projects:selectZipFile")}
                    </Button>
                  )}
                </div>
              </div>
            )}

            {/* 技术栈 */}
            <div className="space-y-4">
              <h3 className="font-mono font-bold uppercase text-sm text-muted-foreground border-b border-border pb-2">{translate("projects:technologyStack")}</h3>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
                {supportedLanguages.map((lang) => (
                  <div
                    key={lang}
                    className={`flex items-center space-x-2 p-2 border cursor-pointer transition-all rounded ${editForm.programming_languages?.includes(lang)
                      ? 'border-primary bg-primary/10 text-primary'
                      : 'border-border hover:border-border text-muted-foreground'
                      }`}
                    onClick={() => handleToggleLanguage(lang)}
                  >
                    <div
                      className={`w-4 h-4 border-2 rounded-sm flex items-center justify-center ${editForm.programming_languages?.includes(lang)
                        ? 'bg-primary border-primary'
                        : 'border-border'
                        }`}
                    >
                      {editForm.programming_languages?.includes(lang) && (
                        <CheckCircle className="w-3 h-3 text-foreground" />
                      )}
                    </div>
                    <span className="text-sm font-mono font-bold uppercase">{lang}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="flex-shrink-0 flex justify-end gap-3 px-6 py-4 bg-muted border-t border-border">
            <Button variant="outline" onClick={() => setShowEditDialog(false)} className="cyber-btn-outline">
              {translate("common:cancel")}
            </Button>
            <Button onClick={handleSaveEdit} className="cyber-btn-primary">
              {translate("projects:saveChanges")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      {/* Delete Dialog */}
      <AlertDialog open={showDeleteDialog} onOpenChange={setShowDeleteDialog}>
        <AlertDialogContent className="cyber-card border-border cyber-dialog p-0 !fixed">
          {/* Terminal Header */}
          <div className="flex items-center gap-2 px-4 py-3 bg-rose-500/10 border-b border-rose-500/30">
            <div className="flex items-center gap-1.5">
              <div className="w-3 h-3 rounded-full bg-red-500/80" />
              <div className="w-3 h-3 rounded-full bg-yellow-500/80" />
              <div className="w-3 h-3 rounded-full bg-green-500/80" />
            </div>
            <span className="ml-2 font-mono text-xs text-rose-600 dark:text-rose-400 tracking-wider">
              confirm_delete@deepaudit
            </span>
          </div>

          <AlertDialogHeader className="p-6">
            <AlertDialogTitle className="font-mono text-lg uppercase tracking-wider flex items-center gap-2 text-foreground">
              <Trash2 className="w-5 h-5 text-rose-600 dark:text-rose-400" />
              {translate("common:confirmDeletion")}
            </AlertDialogTitle>
            <AlertDialogDescription className="text-muted-foreground font-mono">
              {translate("projects:recycleProjectPrompt", { name: projectToDelete?.name })}
            </AlertDialogDescription>
          </AlertDialogHeader>

          <div className="px-6 pb-6">
            <div className="bg-sky-500/10 border border-sky-500/30 p-4 rounded">
              <p className="text-sky-800 dark:text-sky-300 font-bold mb-2 font-mono uppercase text-sm">{translate("projects:systemNotice")}</p>
              <ul className="list-none text-sky-700 dark:text-sky-400/90 space-y-1 text-xs font-mono">
                <li className="flex items-center gap-2"><span className="text-sky-700 dark:text-sky-400">&gt;</span> {translate("projects:projectMovesToTheRecycleBin")}</li>
                <li className="flex items-center gap-2"><span className="text-sky-700 dark:text-sky-400">&gt;</span> {translate("projects:recoverable")}</li>
                <li className="flex items-center gap-2"><span className="text-sky-700 dark:text-sky-400">&gt;</span> {translate("projects:auditDataIsRetained")}</li>
                <li className="flex items-center gap-2"><span className="text-sky-700 dark:text-sky-400">&gt;</span> {translate("projects:deletePermanentlyFromTheRecycleBin")}</li>
              </ul>
            </div>
          </div>

          <AlertDialogFooter className="p-4 border-t border-border bg-muted/50">
            <AlertDialogCancel className="cyber-btn-outline">{translate("common:cancel")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleConfirmDelete}
              className="cyber-btn bg-rose-500/90 border-rose-500/50 text-foreground hover:bg-rose-500"
            >
              {translate("common:confirmDeletion")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
