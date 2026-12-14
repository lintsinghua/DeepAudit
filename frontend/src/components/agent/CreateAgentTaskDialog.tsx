import { useTranslation } from "react-i18next";
import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Bot, FolderOpen, GitBranch, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { BranchSelector } from "@/components/ui/branch-selector";
import FileSelectionDialog from "@/components/audit/FileSelectionDialog";
import { useProjects } from "@/components/audit/hooks/useTaskForm";
import { AgentEngineOptions, AgentMetadataFields } from "@/components/agent/AgentEngineOptions";
import { api } from "@/shared/config/database";
import { validateZipFile } from "@/features/projects/services/repoZipScan";
import { getZipFileInfo, type ZipFileMeta } from "@/shared/utils/zipStorage";
import { createAgentTask, type CreateAgentTaskRequest, type EngineMode } from "@/shared/api/agentTasks";
import { isRepositoryProject } from "@/shared/utils/projectUtils";
import { useAuth } from "@/shared/context/AuthContext";
import { getProjectCapabilities } from "@/shared/utils/permissions";
import type { Project } from "@/shared/types";

const excludes = ["node_modules/**", ".git/**", "dist/**", "build/**", "*.log"];
const lines = (text: string) => [...new Set(text.split(/\r?\n/).map(value => value.trim()).filter(Boolean))];

interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  createStaticTask?: (request: CreateAgentTaskRequest) => Promise<{ id: string }>;
}

function Configuration({ projects: available, loading, close, createStaticTask }: {
  projects: Project[]; loading: boolean; close: () => void; createStaticTask: DialogProps["createStaticTask"];
}) {
  const { t: translate } = useTranslation();
  const navigate = useNavigate();
  const { user } = useAuth();
  const projects = available.filter(p => getProjectCapabilities(p, user).can_scan);
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [branch, setBranch] = useState("");
  const [branches, setBranches] = useState<string[]>([]);
  const [loadingBranches, setLoadingBranches] = useState(false);
  const [archive, setArchive] = useState<ZipFileMeta | null>(null);
  const [replacement, setReplacement] = useState<File | null>(null);
  const [engine, setEngine] = useState<EngineMode>("standard");
  const [concurrency, setConcurrency] = useState("6");
  const [budget, setBudget] = useState("0");
  const [timeout, setTimeoutSeconds] = useState("0");
  const [targets, setTargets] = useState("");
  const [patterns, setPatterns] = useState(excludes.join("\n"));
  const [files, setFiles] = useState("");
  const [filePicker, setFilePicker] = useState(false);
  const [saving, setSaving] = useState(false);
  const project = !loading ? projects.find(item => item.id === projectId) : undefined;
  const canManageSource = getProjectCapabilities(project, user).can_manage_source;
  const repo = !!project && isRepositoryProject(project);

  useEffect(() => {
    let active = true;
    setFiles("");
    setArchive(null);
    setReplacement(null);
    setBranches([]);
    setBranch(project?.default_branch || "");
    setLoadingBranches(repo);
    if (project && !repo) {
      getZipFileInfo(project.id).then(info => { if (active) setArchive(info); });
    } else if (project) {
      const fallback = project.default_branch || "main";
      api.getProjectBranches(project.id).then(result => {
        if (!active) return;
        setBranches(result.branches.length ? result.branches : [fallback]);
        setBranch(result.default_branch || result.branches[0] || fallback);
        if (result.error) toast.error(result.error);
      }).catch(() => {
        if (!active) return;
        setBranches([fallback]); setBranch(fallback); toast.error(translate("agent:couldNotLoadBranchesUsingTheProjectDefault"));
      }).finally(() => { if (active) setLoadingBranches(false); });
    }
    return () => { active = false; };
  }, [project, repo]);

  const sourceReady = repo ? !!project?.repository_url && !!branch.trim() && !loadingBranches : !!archive?.has_file || (canManageSource && !!replacement);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!createStaticTask || !project || !sourceReady || saving) return;
    setSaving(true);
    try {
      if (!repo && canManageSource && replacement) {
        const uploaded = await api.uploadProjectZip(project.id, replacement);
        setArchive({ has_file: true, ...uploaded });
        setReplacement(null);
      }
      const targetFiles = lines(files);
      const vulnerabilities = lines(targets);
      const task = await createStaticTask({
        project_id: project.id,
        name: name.trim() || translate("agent:whiteBoxAudit", { name: project.name }),
        description: description.trim() || undefined,
        engine_mode: engine,
        max_concurrency: Number(concurrency),
        token_budget: Number(budget),
        timeout_seconds: Number(timeout),
        branch_name: repo ? branch : undefined,
        exclude_patterns: lines(patterns),
        target_files: targetFiles.length ? targetFiles : undefined,
        target_vulnerabilities: vulnerabilities.length ? vulnerabilities : undefined,
      });
      close();
      navigate(`/agent-audit/${task.id}`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : translate("agent:couldNotCreateTask"));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
        <div className="space-y-1.5">
          <Label htmlFor="agent-project-select" className="block font-mono text-xs font-bold uppercase text-muted-foreground">
            {translate("common:project")}
          </Label>
          <Select value={projectId} onValueChange={setProjectId} disabled={loading || saving || !projects.length}>
            <SelectTrigger id="agent-project-select" aria-label={translate("common:project")} className="h-10 cyber-input font-mono text-sm">
              <SelectValue placeholder={translate(loading ? "agent:loadingProjects" : projects.length ? "common:selectProject" : "projects:noScannableProjects")} />
            </SelectTrigger>
            <SelectContent className="cyber-dialog border-border max-h-72">
              {projects.map(item => (
                <SelectItem key={item.id} value={item.id} className="font-mono text-sm py-1.5">
                  {item.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        {repo && (
          <div className="flex items-center gap-3 rounded-lg border border-border bg-blue-50 p-3 text-sm dark:bg-blue-950/20">
            <GitBranch className="h-4 w-4 shrink-0 text-blue-600 dark:text-blue-400" />
            <span className="font-mono text-sm text-muted-foreground">{translate("common:branch")}</span>
            {loadingBranches ? (
              <Loader2 className="h-4 w-4 motion-safe:animate-spin text-blue-600 dark:text-blue-400" />
            ) : (
              <BranchSelector className="flex-1" value={branch} branches={branches} onChange={value => { setBranch(value); setFiles(""); }} />
            )}
          </div>
        )}

        {project && !repo && (
          <div className="space-y-2 rounded-lg border border-border bg-muted/40 p-3">
            {archive?.has_file && (
              <p className="font-mono text-sm text-foreground">
                {translate("agent:currentProjectZip")} <span className="text-emerald-600 dark:text-emerald-400">{archive.original_filename}</span>
              </p>
            )}
            {canManageSource ? <label className="block space-y-1.5 font-mono text-xs text-muted-foreground">
              <span>{archive?.has_file ? translate("agent:replaceProjectZipOptional") : translate("agent:projectZip")}</span>
              <Input
                type="file"
                accept=".zip"
                className="h-9 cyber-input font-mono text-xs"
                onChange={event => {
                  const file = event.target.files?.[0];
                  if (!file) { setReplacement(null); return; }
                  const validation = validateZipFile(file);
                  if (!validation.valid) { toast.error(validation.error); event.target.value = ""; setReplacement(null); return; }
                  setFiles(""); setReplacement(file);
                }}
              />
            </label> : <p className="text-sm text-muted-foreground">
              {translate(!archive ? "projects:checkingZipFile" : archive.has_file ? "projects:zipReadOnly" : "projects:zipUnavailable")}
            </p>}
          </div>
        )}

        <AgentEngineOptions
          engine={engine}
          onEngineChange={setEngine}
          concurrency={concurrency}
          onConcurrencyChange={setConcurrency}
          budget={budget}
          onBudgetChange={setBudget}
          timeout={timeout}
          onTimeoutChange={setTimeoutSeconds}
          disabled={saving}
        />

        <details className="rounded-lg border border-border bg-muted/30 p-3">
          <summary className="cursor-pointer rounded font-mono text-xs font-bold uppercase text-muted-foreground hover:text-foreground">
            {translate("agent:taskDetailsAndAuditScope")}
          </summary>
          <div className="mt-3 space-y-3">
            <AgentMetadataFields
              name={name}
              onNameChange={setName}
              defaultNamePlaceholder={project ? translate("agent:whiteBoxAudit", { name: project.name }) : ""}
              description={description}
              onDescriptionChange={setDescription}
              targets={targets}
              onTargetsChange={setTargets}
              disabled={saving}
            />
            <label className="block space-y-1 font-mono text-xs text-muted-foreground">
              <span>{translate("agent:exclusionPatternsOnePerLine")}</span>
              <Textarea className="cyber-input font-mono text-xs" value={patterns} onChange={e => setPatterns(e.target.value)} rows={3} />
            </label>
            <label className="block space-y-1 font-mono text-xs text-muted-foreground">
              <span>{translate("agent:targetFilesOnePathPerLine")}</span>
              <Textarea className="cyber-input font-mono text-xs" value={files} onChange={e => setFiles(e.target.value)} placeholder={translate("agent:leaveBlankToAuditTheEntireProject")} rows={3} />
            </label>
            <Button type="button" size="sm" variant="outline" className="cyber-btn-outline font-mono text-xs" disabled={!sourceReady || !!replacement} onClick={() => setFilePicker(true)}>
              <FolderOpen className="mr-1.5 h-3.5 w-3.5" />
              {translate("agent:selectProjectFiles")}
            </Button>
          </div>
        </details>
      </div>

      <DialogFooter className="cyber-dialog-footer items-center bg-muted px-5 py-3">
        <Button type="button" size="sm" variant="ghost" className="font-mono text-muted-foreground hover:text-foreground" onClick={close}>
          {translate("common:close")}
        </Button>
        <Button type="submit" size="sm" className="cyber-btn-primary font-mono font-bold" disabled={saving || !project || !sourceReady}>
          <Bot className="mr-1.5 h-4 w-4" />
          {saving ? translate("agent:creating") : translate("agent:createAndStartAudit")}
        </Button>
      </DialogFooter>

      {filePicker && (
        <FileSelectionDialog
          open={filePicker}
          onOpenChange={setFilePicker}
          projectId={projectId}
          branch={repo ? branch : undefined}
          excludePatterns={lines(patterns)}
          onConfirm={paths => setFiles(paths.join("\n"))}
        />
      )}
    </form>
  );
}

export default function CreateAgentTaskDialog({ open, onOpenChange, createStaticTask = createAgentTask }: DialogProps) {
  const { t: translate } = useTranslation();
  const { projects, loading, loadProjects } = useProjects();
  useEffect(() => { if (open) void loadProjects(); }, [open, loadProjects]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="audit-config cyber-dialog flex max-h-[88dvh] w-[min(94vw,38rem)] max-w-none flex-col gap-0 overflow-hidden p-0">
        <DialogHeader className="cyber-dialog-header flex-shrink-0 px-5 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-primary/40 bg-primary/15">
              <Bot className="h-5 w-5 text-primary" />
            </div>
            <div>
              <DialogTitle className="font-mono text-base font-bold tracking-normal text-foreground">
                {translate("agent:newWhiteBoxAudit")}
              </DialogTitle>
              <p className="font-mono text-xs text-muted-foreground">
                {translate("agent:crossFileReviewAndEvidenceChains")}
              </p>
            </div>
          </div>
        </DialogHeader>
        {open && <Configuration projects={projects} loading={loading} close={() => onOpenChange(false)} createStaticTask={createStaticTask} />}
      </DialogContent>
    </Dialog>
  );
}
