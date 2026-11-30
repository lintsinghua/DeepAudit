import { useEffect, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { FolderOpen, GitBranch, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { BranchSelector } from "@/components/ui/branch-selector";
import FileSelectionDialog from "@/components/audit/FileSelectionDialog";
import { useProjects } from "@/components/audit/hooks/useTaskForm";
import { api } from "@/shared/config/database";
import { validateZipFile } from "@/features/projects/services/repoZipScan";
import { getZipFileInfo, type ZipFileMeta } from "@/shared/utils/zipStorage";
import { createAgentTask, type AuditProfile, type CreateAgentTaskRequest, type EngineMode } from "@/shared/api/agentTasks";
import { isRepositoryProject } from "@/shared/utils/projectUtils";
import { cn } from "@/shared/utils/utils";
import type { Project } from "@/shared/types";

const engines: { id: EngineMode; label: string; detail: string }[] = [
  { id: "standard", label: "标准引擎（推荐）", detail: "Tree-sitter、离线 SAST、按需 LSP（Layer A）" },
  { id: "deep_joern", label: "深度增强 / Joern", detail: "Layer A + Joern CPG 跨文件污点分析（Apache 2.0）" },
  { id: "deep_codeql", label: "深度增强 / CodeQL", detail: "Layer A + GitHub CodeQL CLI" },
];
const profiles: { id: AuditProfile; label: string }[] = [
  { id: "quick", label: "快速高危优先" }, { id: "standard", label: "平衡整仓" }, { id: "deep", label: "深度全量切片 + 变体扩扫" },
];
const profileDefaultBudgets: Record<AuditProfile, string> = {
  quick: "5000000",
  standard: "15000000",
  deep: "30000000",
};
const profileHints: Record<AuditProfile, string> = {
  quick: "聚焦 Top 4 高危切片（默认 5,000,000 Token，填 0 为不限）",
  standard: "覆盖 Top 12 关键切片（默认 15,000,000 Token，填 0 为不限）",
  deep: "覆盖 Top 30 切片并开启变体扩扫（默认 30,000,000 Token，填 0 为不限）",
};
const excludes = ["node_modules/**", ".git/**", "dist/**", "build/**", "*.log"];
const lines = (text: string) => [...new Set(text.split(/\r?\n/).map(value => value.trim()).filter(Boolean))];

interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  createStaticTask?: (request: CreateAgentTaskRequest) => Promise<{ id: string }>;
}

function Configuration({ projects, loading, close, createStaticTask }: {
  projects: Project[]; loading: boolean; close: () => void; createStaticTask: DialogProps["createStaticTask"];
}) {
  const navigate = useNavigate();
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [branch, setBranch] = useState("");
  const [branches, setBranches] = useState<string[]>([]);
  const [loadingBranches, setLoadingBranches] = useState(false);
  const [archive, setArchive] = useState<ZipFileMeta | null>(null);
  const [replacement, setReplacement] = useState<File | null>(null);
  const [engine, setEngine] = useState<EngineMode>("standard");
  const [profile, setProfile] = useState<AuditProfile>("standard");
  const [concurrency, setConcurrency] = useState("4");
  const [budget, setBudget] = useState(profileDefaultBudgets.standard);
  const [budgetTouched, setBudgetTouched] = useState(false);
  const [timeout, setTimeoutSeconds] = useState("1800");
  const [targets, setTargets] = useState("");
  const [patterns, setPatterns] = useState(excludes.join("\n"));
  const [files, setFiles] = useState("");
  const [filePicker, setFilePicker] = useState(false);
  const [saving, setSaving] = useState(false);
  const project = projects.find(item => item.id === projectId);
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
        setBranches([fallback]); setBranch(fallback); toast.error("加载分支失败，已使用项目默认分支");
      }).finally(() => { if (active) setLoadingBranches(false); });
    }
    return () => { active = false; };
  }, [project, repo]);

  const sourceReady = repo ? !!project?.repository_url && !!branch.trim() && !loadingBranches : !!archive?.has_file || !!replacement;
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!createStaticTask || !project || !sourceReady || saving) return;
    setSaving(true);
    try {
      if (!repo && replacement) {
        const uploaded = await api.uploadProjectZip(project.id, replacement);
        setArchive({ has_file: true, ...uploaded });
        setReplacement(null);
      }
      const targetFiles = lines(files);
      const vulnerabilities = lines(targets);
      const task = await createStaticTask({
        project_id: project.id, name: name.trim() || `${project.name} 白盒审计`, description: description.trim() || undefined,
        engine_mode: engine, audit_profile: profile, max_concurrency: Number(concurrency),
        token_budget: Number(budget), timeout_seconds: Number(timeout), branch_name: repo ? branch : undefined,
        exclude_patterns: lines(patterns), target_files: targetFiles.length ? targetFiles : undefined,
        target_vulnerabilities: vulnerabilities.length ? vulnerabilities : undefined,
      });
      close();
      navigate(`/agent-audit/${task.id}`);
    } catch (error) { toast.error(error instanceof Error ? error.message : "创建任务失败"); }
    finally { setSaving(false); }
  }

  const numericFields = [
    { key: "concurrency", label: "最大并发数", value: concurrency, set: setConcurrency },
    { key: "tokens", label: "Token 预算", value: budget, set: (value: string) => { setBudgetTouched(true); setBudget(value); } },
    { key: "timeout", label: "超时（秒）", value: timeout, set: setTimeoutSeconds },
  ];
  return <form onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
    <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
      <label className="block space-y-1.5 text-sm font-medium">项目
        <select required className="block h-10 w-full rounded-md border border-input bg-background px-3" value={projectId} onChange={e => setProjectId(e.target.value)} disabled={loading || saving}>
          <option value="">{loading ? "正在加载项目…" : "选择项目"}</option>
          {projects.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      {repo && <div className="flex items-center gap-3 text-sm"><GitBranch size={16} /><span>分支</span>
        {loadingBranches ? <Loader2 className="size-4 motion-safe:animate-spin" /> :
          <BranchSelector className="flex-1" value={branch} branches={branches} onChange={value => { setBranch(value); setFiles(""); }} />}
      </div>}
      {project && !repo && <div className="space-y-2">
        {archive?.has_file && <p className="text-sm">当前项目 ZIP <span className="font-mono">{archive.original_filename}</span></p>}
        <label className="block space-y-1 text-sm">{archive?.has_file ? "替换项目 ZIP（可选）" : "项目 ZIP"}
          <Input type="file" accept=".zip" onChange={event => {
            const file = event.target.files?.[0];
            if (!file) { setReplacement(null); return; }
            const validation = validateZipFile(file);
            if (!validation.valid) { toast.error(validation.error); event.target.value = ""; setReplacement(null); return; }
            setFiles(""); setReplacement(file);
          }} />
        </label>
      </div>}
      <fieldset className="space-y-2">
        <legend className="mb-2 text-sm font-semibold">分析引擎</legend>
        {engines.map(item => <label key={item.id} className={cn("flex cursor-pointer items-start gap-3 rounded-lg border border-border px-3 py-2.5 transition-colors focus-within:ring-2 focus-within:ring-primary", engine === item.id && "border-primary/50 bg-primary/5")}>
          <input type="radio" className="mt-1 accent-primary focus:outline-none" name="engine_mode" value={item.id} checked={engine === item.id} onChange={() => setEngine(item.id)} />
          <span><strong className="block text-sm font-medium">{item.label}</strong><span className="text-xs text-muted-foreground">{item.detail}</span></span>
        </label>)}
        {engine === "deep_codeql" && <p className="rounded-md bg-amber-500/10 px-3 py-2 text-xs leading-relaxed">
          CodeQL 免费仓库分析适用于符合条款的开源项目或学术研究。私有商业仓库需要相应授权。{" "}
          <a className="underline underline-offset-2" href="https://github.com/github/codeql-cli-binaries/blob/main/LICENSE.md" target="_blank" rel="noreferrer">GitHub CodeQL 许可条款</a>
        </p>}
      </fieldset>
      <fieldset><legend className="mb-2 text-sm font-semibold">审计档位</legend>
        <div className="grid gap-2 sm:grid-cols-[1fr_1fr_1.6fr]">{profiles.map(item => <label key={item.id} className={cn("flex cursor-pointer items-center justify-center rounded-md border border-border px-2 py-2 text-sm focus-within:ring-2 focus-within:ring-primary", profile === item.id && "border-primary/50 bg-primary/10 font-semibold")}>
          <input type="radio" name="audit_profile" value={item.id} checked={profile === item.id} onChange={() => {
            setProfile(item.id);
            if (!budgetTouched) setBudget(profileDefaultBudgets[item.id]);
          }} className="sr-only" />{item.label}
        </label>)}</div>
        <p className="mt-1.5 text-xs text-muted-foreground">{profileHints[profile]}</p>
      </fieldset>
      <fieldset><legend className="mb-2 text-sm font-semibold">并发与预算</legend>
        <div className="grid grid-cols-3 gap-2">{numericFields.map(field => <label key={field.key} className="space-y-1 text-xs text-muted-foreground">{field.label}
          <Input type="number" required min={field.key === "tokens" ? "0" : "1"} step="1" value={field.value} onChange={e => field.set(e.target.value)} className="h-9 px-2 text-sm text-foreground" /></label>)}</div>
      </fieldset>
      <details className="rounded-lg border border-border p-3"><summary className="cursor-pointer rounded text-sm font-semibold">任务信息与审计范围</summary>
        <div className="mt-3 space-y-3">
          <label className="block space-y-1 text-sm">任务名称<Input value={name} maxLength={255} onChange={e => setName(e.target.value)} placeholder={project ? `${project.name} 白盒审计` : ""} /></label>
          <label className="block space-y-1 text-sm">任务描述<Textarea value={description} onChange={e => setDescription(e.target.value)} rows={2} /></label>
          <label className="block space-y-1 text-sm">目标漏洞类型（每行一项）<Textarea value={targets} onChange={e => setTargets(e.target.value)} placeholder="使用默认类型" rows={2} /></label>
          <label className="block space-y-1 text-sm">排除模式（每行一项）<Textarea className="font-mono text-xs" value={patterns} onChange={e => setPatterns(e.target.value)} rows={3} /></label>
          <label className="block space-y-1 text-sm">目标文件（每行一路径）<Textarea className="font-mono text-xs" value={files} onChange={e => setFiles(e.target.value)} placeholder="留空时审计整个项目" rows={3} /></label>
          <Button type="button" size="sm" variant="outline" disabled={!sourceReady || !!replacement} onClick={() => setFilePicker(true)}><FolderOpen />从项目选择文件</Button>
        </div>
      </details>
    </div>
    <DialogFooter className="items-center px-5 py-3">
      <Button type="button" size="sm" variant="ghost" onClick={close}>关闭</Button>
      <Button type="submit" size="sm" disabled={saving || !project || !sourceReady}>{saving ? "正在创建…" : "创建并启动审计"}</Button>
    </DialogFooter>
    {filePicker && <FileSelectionDialog open={filePicker} onOpenChange={setFilePicker} projectId={projectId} branch={repo ? branch : undefined} excludePatterns={lines(patterns)} onConfirm={paths => setFiles(paths.join("\n"))} />}
  </form>;
}

export default function CreateAgentTaskDialog({ open, onOpenChange, createStaticTask = createAgentTask }: DialogProps) {
  const { projects, loading, loadProjects } = useProjects();
  useEffect(() => { if (open) void loadProjects(); }, [open, loadProjects]);
  return <Dialog open={open} onOpenChange={onOpenChange}>
    <DialogContent aria-describedby={undefined} className="audit-config flex max-h-[88dvh] w-[min(94vw,36rem)] max-w-none flex-col gap-0 rounded-xl">
      <DialogHeader className="border-b border-border px-5 py-4"><DialogTitle className="text-lg font-semibold tracking-normal">新建白盒审计</DialogTitle></DialogHeader>
      {open && <Configuration projects={projects} loading={loading} close={() => onOpenChange(false)} createStaticTask={createStaticTask} />}
    </DialogContent>
  </Dialog>;
}
