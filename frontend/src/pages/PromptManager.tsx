/**
 * Prompt Template Manager Page
 * Cyberpunk Terminal Aesthetic
 */

import { useTranslation } from "react-i18next";
import i18n from "@/i18n";
import { useAuth } from "@/shared/context/AuthContext";
import { useState, useEffect } from 'react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Switch } from '@/components/ui/switch';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ScrollArea } from '@/components/ui/scroll-area';
import { toast } from 'sonner';
import {
  Plus,
  Trash2,
  Edit,
  Copy,
  Play,
  FileText,
  Sparkles,
  Check,
  Loader2,
  Terminal,
  MessageSquare,
  Shield,

  Code,
  AlertTriangle,
  Activity,
} from 'lucide-react';
import {
  getPromptTemplates,
  createPromptTemplate,
  updatePromptTemplate,
  setDefaultPromptTemplate,
  deletePromptTemplate,
  testPromptTemplate,
  type PromptTemplate,
  type PromptTemplateCreate,
} from '@/shared/api/prompts';
import { TEST_CODE_SAMPLES, TEMPLATE_TEST_CODES } from './prompt-manager/testCodeSamples';

const TEMPLATE_TYPES = [
  { value: 'system', get label() { return i18n.t("rulesPrompts:systemPrompt"); } },
  { value: 'user', get label() { return i18n.t("rulesPrompts:userPrompt"); } },
  { value: 'analysis', get label() { return i18n.t("rulesPrompts:analysisPrompt"); } },
];

const getTemplateIcon = (type: string) => {
  switch (type) {
    case 'system': return Shield;
    case 'user': return MessageSquare;
    case 'analysis': return Code;
    default: return FileText;
  }
};

export default function PromptManager() {
  const { t: translate } = useTranslation();
  const { isAdmin } = useAuth();
  const [updating, setUpdating] = useState(false);
  const [templates, setTemplates] = useState<PromptTemplate[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [showEditDialog, setShowEditDialog] = useState(false);
  const [showTestDialog, setShowTestDialog] = useState(false);
  const [selectedTemplate, setSelectedTemplate] = useState<PromptTemplate | null>(null);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<any>(null);
  const [form, setForm] = useState<PromptTemplateCreate>({
    name: '', description: '', template_type: 'system', content_zh: '', content_en: '', is_active: true,
  });
  const [testForm, setTestForm] = useState({ language: 'python', code: TEST_CODE_SAMPLES.python, promptLang: 'zh' as 'zh' | 'en' });
  const [showViewDialog, setShowViewDialog] = useState(false);
  const [viewTemplate, setViewTemplate] = useState<PromptTemplate | null>(null);

  useEffect(() => { loadTemplates(); }, []);

  const loadTemplates = async () => {
    try {
      setLoading(true);
      const response = await getPromptTemplates();
      setTemplates(response.items);
    } catch (error) {
      toast.error(translate("rulesPrompts:couldNotLoadPromptTemplates"));
    } finally {
      setLoading(false);
    }
  };

  const handleCreate = async () => {
    try {
      await createPromptTemplate(form);
      toast.success(translate("rulesPrompts:created"));
      setShowCreateDialog(false);
      resetForm();
      loadTemplates();
    } catch (error) { toast.error(translate("rulesPrompts:couldNotCreate")); }
  };

  const handleUpdate = async () => {
    if (!selectedTemplate) return;
    try {
      await updatePromptTemplate(selectedTemplate.id, form);
      toast.success(translate("rulesPrompts:updated"));
      setShowEditDialog(false);
      loadTemplates();
    } catch (error) { toast.error(translate("common:updateFailed")); }
  };

  const changeSystemSetting = async (template: PromptTemplate, action: "default" | "toggle") => {
    if (!isAdmin || updating) return;
    setUpdating(true);
    try {
      if (action === "default") await setDefaultPromptTemplate(template.id);
      else await updatePromptTemplate(template.id, { is_active: !template.is_active });
      toast.success(translate("rulesPrompts:updated"));
      await loadTemplates();
    } catch {
      toast.error(translate("common:updateFailed"));
    } finally {
      setUpdating(false);
    }
  };

  const handleDelete = async (id: string) => {
    if (!confirm(translate("rulesPrompts:deleteThisTemplate"))) return;
    try {
      await deletePromptTemplate(id);
      toast.success(translate("common:deleted"));
      loadTemplates();
    } catch (error: any) { toast.error(error.message || translate("common:couldNotDelete")); }
  };

  const handleTest = async () => {
    if (!selectedTemplate) return;
    const content = testForm.promptLang === 'zh'
      ? (selectedTemplate.content_zh || selectedTemplate.content_en || '')
      : (selectedTemplate.content_en || selectedTemplate.content_zh || '');
    if (!content) { toast.error(translate("rulesPrompts:enterAPrompt")); return; }
    setTesting(true);
    setTestResult(null);
    try {
      const result = await testPromptTemplate({ content, language: testForm.language, code: testForm.code, output_language: testForm.promptLang });
      setTestResult(result);
      if (result.success) toast.success(translate("rulesPrompts:testCompletedInS", { execution_time: result.execution_time }));
      else toast.error(result.error || translate("rulesPrompts:testFailed"));
    } catch (error: any) { toast.error(error.message || translate("rulesPrompts:testFailed")); }
    finally { setTesting(false); }
  };

  const resetForm = () => {
    setForm({ name: '', description: '', template_type: 'system', content_zh: '', content_en: '', is_active: true });
  };

  const openEditDialog = (template: PromptTemplate) => {
    setSelectedTemplate(template);
    setForm({ name: template.name, description: template.description || '', template_type: template.template_type, content_zh: template.content_zh || '', content_en: template.content_en || '', is_active: template.is_active });
    setShowEditDialog(true);
  };

  const openTestDialog = (template: PromptTemplate) => {
    setSelectedTemplate(template);
    setTestResult(null);

    const templateCodes = TEMPLATE_TEST_CODES[template.name];
    const defaultLang = 'python';
    if (templateCodes && templateCodes[defaultLang]) {
      setTestForm(prev => ({
        ...prev,
        language: defaultLang,
        code: templateCodes[defaultLang]
      }));
    } else {
      setTestForm(prev => ({
        ...prev,
        language: defaultLang,
        code: TEST_CODE_SAMPLES[defaultLang]
      }));
    }

    setShowTestDialog(true);
  };

  const openViewDialog = (template: PromptTemplate) => {
    setViewTemplate(template);
    setShowViewDialog(true);
  };

  const copyToClipboard = (text: string) => {
    navigator.clipboard.writeText(text);
    toast.success(translate("common:copiedToClipboard"));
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

      {/* Stats Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4 relative z-10">
        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("rulesPrompts:totalTemplates")}</p>
              <p className="stat-value text-primary">{templates.length}</p>
            </div>
            <div className="stat-icon text-primary">
              <FileText className="w-6 h-6" />
            </div>
          </div>
        </div>

        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("rulesPrompts:systemTemplates")}</p>
              <p className="stat-value text-sky-600 dark:text-sky-400">{templates.filter(t => t.is_system).length}</p>
            </div>
            <div className="stat-icon text-sky-600 dark:text-sky-400">
              <Shield className="w-6 h-6" />
            </div>
          </div>
        </div>

        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("rulesPrompts:customTemplates")}</p>
              <p className="stat-value text-emerald-600 dark:text-emerald-400">{templates.filter(t => !t.is_system).length}</p>
            </div>
            <div className="stat-icon text-emerald-600 dark:text-emerald-400">
              <Sparkles className="w-6 h-6" />
            </div>
          </div>
        </div>

        <div className="cyber-card p-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="stat-label">{translate("rulesPrompts:enabled")}</p>
              <p className="stat-value text-amber-600 dark:text-amber-400">{templates.filter(t => t.is_active).length}</p>
            </div>
            <div className="stat-icon text-amber-600 dark:text-amber-400">
              <Activity className="w-6 h-6" />
            </div>
          </div>
        </div>
      </div>

      {/* Action Bar */}
      <div className="cyber-card p-0 relative z-10">
        <div className="cyber-card-header">
          <Terminal className="w-5 h-5 text-primary" />
          <h3 className="text-lg font-bold uppercase tracking-wider text-foreground">{translate("rulesPrompts:promptTemplates")}</h3>
          <div className="ml-auto">
            <Button onClick={() => { resetForm(); setShowCreateDialog(true); }} className="cyber-btn-primary h-9">
              <Plus className="w-4 h-4 mr-2" />
              {translate("rulesPrompts:newTemplate")}
            </Button>
          </div>
        </div>
      </div>

      {/* Templates Grid */}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3 relative z-10">
        {templates.length === 0 ? (
          <div className="col-span-full cyber-card p-16">
            <div className="empty-state">
              <FileText className="empty-state-icon" />
              <p className="empty-state-title">{translate("rulesPrompts:noPromptTemplatesYet")}</p>
              <p className="empty-state-description">{translate("rulesPrompts:selectNewTemplateToCreateACustomPrompt")}</p>
              <Button className="cyber-btn-primary h-12 px-8 mt-6" onClick={() => { resetForm(); setShowCreateDialog(true); }}>
                <Plus className="w-5 h-5 mr-2" />
                {translate("rulesPrompts:createTemplate")}
              </Button>
            </div>
          </div>
        ) : (
          templates.map(template => {
            const TemplateIcon = getTemplateIcon(template.template_type);
            return (
              <div key={template.id} className={`cyber-card p-0 ${!template.is_active ? 'opacity-60' : ''}`}>
                {/* Template Header */}
                <div className="p-5 border-b border-border">
                  <div className="flex items-start justify-between mb-3">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 bg-muted border border-border flex items-center justify-center rounded">
                        <TemplateIcon className="w-5 h-5 text-muted-foreground" />
                      </div>
                      <div>
                        <h3 className="font-bold text-base text-foreground uppercase">{template.name}</h3>
                        <p className="text-xs text-muted-foreground line-clamp-1">{template.description}</p>
                      </div>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {template.is_system && <Badge className="cyber-badge-info">{translate("common:system")}</Badge>}
                    {template.is_default && <Badge className="cyber-badge-success">{translate("rulesPrompts:default")}</Badge>}
                    <Badge className="cyber-badge-muted">{TEMPLATE_TYPES.find(t => t.value === template.template_type)?.label}</Badge>
                    {isAdmin && template.is_system && (
                      <Switch className="ml-auto" checked={template.is_active} disabled={updating}
                        aria-label={translate("rulesPrompts:toggleTemplate", { name: template.name })}
                        onCheckedChange={() => changeSystemSetting(template, "toggle")} />
                    )}
                  </div>
                </div>

                {/* Template Content Preview */}
                <div className="p-4">
                  <div
                    className="cyber-bg-elevated p-3 border border-border font-mono mb-4 cursor-pointer hover:border-primary/40 transition-colors rounded"
                    onClick={() => openViewDialog(template)}
                    title={translate("rulesPrompts:clickToViewFullContent")}
                  >
                    <p className="text-xs leading-relaxed text-slate-800 dark:text-emerald-400 line-clamp-3 break-words">
                      {template.content_zh || template.content_en || translate("rulesPrompts:noContent")}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-1">
                    <div className="flex gap-1">
                      <Button variant="ghost" size="sm" onClick={() => openViewDialog(template)} className="cyber-btn-ghost h-8 px-2">
                        <FileText className="w-4 h-4 mr-1" />
                        {translate("rulesPrompts:view")}
                      </Button>
                      <Button variant="ghost" size="sm" onClick={() => openTestDialog(template)} className="cyber-btn-ghost h-8 px-2">
                        <Play className="w-4 h-4 mr-1" />
                        {translate("common:test")}
                      </Button>
                      <Button variant="ghost" size="sm" onClick={() => copyToClipboard(template.content_zh || template.content_en || '')} className="cyber-btn-ghost h-8 px-2">
                        <Copy className="w-4 h-4 mr-1" />
                        {translate("common:copy")}
                      </Button>
                    </div>
                    <div className="flex gap-1">
                      {isAdmin && !template.is_default && (
                        <Button variant="ghost" size="sm" disabled={updating || !template.is_active}
                          className="cyber-btn-ghost h-8 px-2" onClick={() => changeSystemSetting(template, "default")}>
                          {translate("rulesPrompts:setDefault")}
                        </Button>
                      )}
                      {!template.is_system && (
                        <>
                          <Button variant="ghost" size="icon" onClick={() => openEditDialog(template)} className="cyber-btn-ghost h-8 w-8">
                            <Edit className="w-4 h-4" />
                          </Button>
                          <Button variant="ghost" size="icon" onClick={() => handleDelete(template.id)} className="h-8 w-8 hover:bg-rose-500/20 hover:text-rose-400">
                            <Trash2 className="w-4 h-4" />
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Create/Edit Dialog */}
      <Dialog open={showCreateDialog || showEditDialog} onOpenChange={(open) => { if (!open) { setShowCreateDialog(false); setShowEditDialog(false); } }}>
        <DialogContent className="!w-[min(90vw,700px)] !max-w-none max-h-[85vh] flex flex-col p-0 gap-0 cyber-dialog border border-border rounded-lg">
          <DialogHeader className="px-6 py-4 border-b border-border flex-shrink-0 bg-muted">
            <DialogTitle className="flex items-center gap-3 font-mono text-foreground">
              <div className="p-2 bg-primary/20 rounded border border-primary/30">
                <Terminal className="w-5 h-5 text-primary" />
              </div>
              <div>
                <span className="text-base font-bold uppercase tracking-wider">
                  {showEditDialog ? translate("rulesPrompts:editTemplate") : translate("rulesPrompts:newTemplate")}
                </span>
              </div>
            </DialogTitle>
          </DialogHeader>
          <div className="flex-1 min-h-0 overflow-y-auto p-6 space-y-4">
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-2">
                <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("rulesPrompts:templateName")}</Label>
                <Input value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} placeholder={translate("rulesPrompts:eGSecurityReview")} className="cyber-input" />
              </div>
              <div className="space-y-2">
                <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("rulesPrompts:templateType")}</Label>
                <Select value={form.template_type} onValueChange={v => setForm({ ...form, template_type: v })}>
                  <SelectTrigger className="cyber-input"><SelectValue /></SelectTrigger>
                  <SelectContent className="cyber-dialog border-border">
                    {TEMPLATE_TYPES.map(t => <SelectItem key={t.value} value={t.value}>{t.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="space-y-2">
              <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("common:description")}</Label>
              <Input value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} placeholder={translate("rulesPrompts:describeThePurposeOfThisTemplate")} className="cyber-input" />
            </div>
            <Tabs defaultValue="zh" className="w-full">
              <TabsList className="grid w-full grid-cols-2 bg-muted border border-border p-1 h-auto gap-1 rounded">
                <TabsTrigger value="zh" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase py-2 text-muted-foreground transition-all rounded-sm text-xs">
                  {translate("rulesPrompts:chinesePrompt")}
                </TabsTrigger>
                <TabsTrigger value="en" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase py-2 text-muted-foreground transition-all rounded-sm text-xs">
                  {translate("rulesPrompts:englishPrompt")}
                </TabsTrigger>
              </TabsList>
              <TabsContent value="zh" className="mt-4">
                <Textarea value={form.content_zh} onChange={e => setForm({ ...form, content_zh: e.target.value })} placeholder={translate("rulesPrompts:enterAPromptInChinese")} rows={12} className="cyber-input font-mono text-sm text-slate-800 dark:text-emerald-400" />
              </TabsContent>
              <TabsContent value="en" className="mt-4">
                <Textarea value={form.content_en} onChange={e => setForm({ ...form, content_en: e.target.value })} placeholder={translate("common:uiEnterEnglishPromptContent")} rows={12} className="cyber-input font-mono text-sm text-slate-800 dark:text-emerald-400" />
              </TabsContent>
            </Tabs>
            <div className="flex items-center gap-2">
              <Switch checked={form.is_active} onCheckedChange={v => setForm({ ...form, is_active: v })} />
              <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("rulesPrompts:enableThisTemplate")}</Label>
            </div>
          </div>
          <DialogFooter className="flex-shrink-0 flex justify-end gap-3 px-6 py-4 bg-muted border-t border-border">
            <Button variant="outline" onClick={() => { setShowCreateDialog(false); setShowEditDialog(false); }} className="cyber-btn-outline">{translate("common:cancel")}</Button>
            <Button onClick={showEditDialog ? handleUpdate : handleCreate} className="cyber-btn-primary">{showEditDialog ? translate("common:save") : translate("rulesPrompts:create")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Test Dialog */}
      <Dialog open={showTestDialog} onOpenChange={setShowTestDialog}>
        <DialogContent className="!w-[min(95vw,1200px)] !max-w-none max-h-[85vh] flex flex-col p-0 gap-0 cyber-dialog border border-border rounded-lg">
          <DialogHeader className="px-6 py-4 border-b border-border flex-shrink-0 bg-muted">
            <DialogTitle className="flex items-center gap-3 font-mono text-foreground">
              <div className="p-2 bg-violet-500/20 rounded border border-violet-500/30">
                <Sparkles className="w-5 h-5 text-violet-700 dark:text-violet-400" />
              </div>
              <div>
                <span className="text-base font-bold uppercase tracking-wider">
                  {translate("rulesPrompts:testPrompt")} {selectedTemplate?.name}
                </span>
                <p className="text-xs text-muted-foreground font-normal mt-0.5">{translate("rulesPrompts:testThePromptAgainstSampleCode")}</p>
              </div>
            </DialogTitle>
          </DialogHeader>
          <div className="flex-1 min-h-0 overflow-y-auto p-6 grid grid-cols-2 gap-6">
            {/* Left: Input */}
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-2">
                  <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("common:programmingLanguage")}</Label>
                  <Select value={testForm.language} onValueChange={v => {
                    const templateCodes = selectedTemplate ? TEMPLATE_TEST_CODES[selectedTemplate.name] : null;
                    const code = templateCodes?.[v] || TEST_CODE_SAMPLES[v] || TEST_CODE_SAMPLES.python;
                    setTestForm({ ...testForm, language: v, code });
                  }}>
                    <SelectTrigger className="cyber-input"><SelectValue /></SelectTrigger>
                    <SelectContent className="cyber-dialog border-border">
                      <SelectItem value="python">Python</SelectItem>
                      <SelectItem value="javascript">JavaScript</SelectItem>
                      <SelectItem value="java">Java</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-2">
                  <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("rulesPrompts:promptLanguage")}</Label>
                  <Select value={testForm.promptLang} onValueChange={(v: 'zh' | 'en') => setTestForm({ ...testForm, promptLang: v })}>
                    <SelectTrigger className="cyber-input"><SelectValue /></SelectTrigger>
                    <SelectContent className="cyber-dialog border-border">
                      <SelectItem value="zh">{translate("rulesPrompts:chinesePrompt")}</SelectItem>
                      <SelectItem value="en">{translate("rulesPrompts:englishPrompt")}</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>
              <div className="space-y-2">
                <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("rulesPrompts:testCode")}</Label>
                <Textarea value={testForm.code} onChange={e => setTestForm({ ...testForm, code: e.target.value })} rows={10} className="cyber-input font-mono text-sm text-slate-800 dark:text-emerald-400" />
              </div>
              <Button onClick={handleTest} disabled={testing} className="w-full cyber-btn-primary h-12">
                {testing ? (<><Loader2 className="w-4 h-4 mr-2 animate-spin" />{translate("common:analyzingProgress")}</>) : (<><Play className="w-4 h-4 mr-2" />{translate("rulesPrompts:runTest")}</>)}
              </Button>
            </div>
            {/* Right: Results */}
            <div className="space-y-4">
              <Label className="text-xs font-bold text-muted-foreground uppercase">{translate("common:analysisResults")}</Label>
              <div className="border border-border h-[400px] overflow-auto cyber-bg-elevated rounded">
                {testResult ? (
                  testResult.success ? (
                    <div className="flex flex-col h-full">
                      {/* Success Header */}
                      <div className="flex items-center justify-between p-3 bg-emerald-500/10 border-b border-emerald-500/30">
                        <div className="flex items-center gap-2 text-emerald-700 dark:text-emerald-400 font-bold">
                          <Check className="w-5 h-5" />
                          <span className="uppercase text-sm">{translate("rulesPrompts:analysisComplete")}</span>
                        </div>
                        <Badge className="cyber-badge-muted font-mono">
                          {testResult.execution_time}s
                        </Badge>
                      </div>

                      {/* Quality Score */}
                      {testResult.result?.quality_score !== undefined && (
                        <div className="p-3 bg-muted border-b border-border flex items-center justify-between">
                          <span className="text-xs font-bold uppercase text-muted-foreground">{translate("common:qualityScore")}</span>
                          <div className="flex items-center gap-2">
                            <div className={`text-2xl font-bold ${testResult.result.quality_score >= 80 ? 'text-emerald-700 dark:text-emerald-400' :
                              testResult.result.quality_score >= 60 ? 'text-amber-700 dark:text-amber-400' : 'text-rose-700 dark:text-rose-400'
                              }`}>
                              {testResult.result.quality_score}
                            </div>
                            <span className="text-xs text-muted-foreground">/ 100</span>
                          </div>
                        </div>
                      )}

                      {/* Issues List */}
                      <ScrollArea className="flex-1 p-3">
                        {testResult.result?.issues?.length > 0 ? (
                          <div className="space-y-3">
                            <div className="flex items-center justify-between mb-2">
                              <span className="text-xs font-bold uppercase text-muted-foreground">{translate("common:issuesFound")}</span>
                              <Badge className="cyber-badge-danger">
                                {testResult.result.issues.length} {translate("common:items")}
                              </Badge>
                            </div>
                            {testResult.result.issues.map((issue: any, idx: number) => (
                              <div key={idx} className="cyber-card p-0 overflow-hidden">
                                <div className={`px-3 py-2 border-b border-border flex items-center justify-between ${issue.severity === 'critical' ? 'bg-rose-500/20 text-rose-700 dark:text-rose-400' :
                                  issue.severity === 'high' ? 'bg-orange-500/20 text-orange-700 dark:text-orange-400' :
                                    issue.severity === 'medium' ? 'bg-amber-500/20 text-amber-700 dark:text-amber-400' : 'bg-sky-500/20 text-sky-700 dark:text-sky-400'
                                  }`}>
                                  <span className="font-bold text-xs uppercase">{issue.severity}</span>
                                  {issue.line && <span className="text-xs opacity-80">{translate("common:lines")} {issue.line}</span>}
                                </div>
                                <div className="p-3">
                                  <h4 className="font-bold text-sm mb-1 text-foreground">{issue.title}</h4>
                                  {issue.description && (
                                    <p className="text-xs text-muted-foreground leading-relaxed">{issue.description}</p>
                                  )}
                                  {issue.suggestion && (
                                    <div className="mt-2 p-2 bg-sky-500/10 border-l-2 border-sky-500 rounded-r">
                                      <p className="text-xs text-sky-700 dark:text-sky-300">
                                        <span className="font-bold">{translate("rulesPrompts:suggestion")} </span>
                                        {issue.suggestion}
                                      </p>
                                    </div>
                                  )}
                                </div>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div className="text-center py-8">
                            <div className="w-12 h-12 bg-emerald-500/20 border border-emerald-500/30 flex items-center justify-center mx-auto mb-3 rounded">
                              <Check className="w-6 h-6 text-emerald-700 dark:text-emerald-400" />
                            </div>
                            <p className="font-bold text-emerald-700 dark:text-emerald-400 uppercase text-sm">{translate("common:noIssuesFound")}</p>
                            <p className="text-xs text-muted-foreground mt-1">{translate("rulesPrompts:codeQualityLooksGood")}</p>
                          </div>
                        )}
                      </ScrollArea>
                    </div>
                  ) : (
                    <div className="flex flex-col h-full">
                      {/* Error Header */}
                      <div className="flex items-center justify-between p-3 bg-rose-500/10 border-b border-rose-500/30">
                        <div className="flex items-center gap-2 text-rose-700 dark:text-rose-400 font-bold">
                          <AlertTriangle className="w-5 h-5" />
                          <span className="uppercase text-sm">{translate("rulesPrompts:testFailed")}</span>
                        </div>
                        {testResult.execution_time && (
                          <Badge className="cyber-badge-muted font-mono">
                            {testResult.execution_time}s
                          </Badge>
                        )}
                      </div>
                      {/* Error Details */}
                      <div className="flex-1 p-4">
                        <div className="bg-rose-500/10 border border-rose-500/30 p-4 h-full overflow-auto rounded">
                          <pre className="text-sm text-rose-700 dark:text-rose-400 font-mono whitespace-pre-wrap break-words">
                            {testResult.error || translate("common:unknownError")}
                          </pre>
                        </div>
                      </div>
                    </div>
                  )
                ) : (
                  <div className="flex flex-col items-center justify-center h-full text-muted-foreground">
                    <div className="w-16 h-16 bg-muted border border-border flex items-center justify-center mb-4 rounded">
                      <Play className="w-8 h-8 opacity-50" />
                    </div>
                    <p className="font-mono uppercase text-sm">{translate("rulesPrompts:selectRunTest")}</p>
                    <p className="font-mono text-xs mt-1">{translate("rulesPrompts:viewAnalysisResults")}</p>
                  </div>
                )}
              </div>
            </div>
          </div>
          <DialogFooter className="flex-shrink-0 flex justify-end gap-3 px-6 py-4 bg-muted border-t border-border">
            <Button variant="outline" onClick={() => setShowTestDialog(false)} className="cyber-btn-outline">{translate("common:close")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* View Dialog */}
      <Dialog open={showViewDialog} onOpenChange={setShowViewDialog}>
        <DialogContent className="!w-[min(90vw,800px)] !max-w-none max-h-[85vh] flex flex-col p-0 gap-0 cyber-dialog border border-border rounded-lg">
          <DialogHeader className="px-6 py-4 border-b border-border flex-shrink-0 bg-muted">
            <DialogTitle className="flex items-center gap-3 font-mono text-foreground">
              <div className="p-2 bg-primary/20 rounded border border-primary/30">
                <FileText className="w-5 h-5 text-primary" />
              </div>
              <div>
                <span className="text-base font-bold uppercase tracking-wider">
                  {viewTemplate?.name}
                </span>
                <p className="text-xs text-muted-foreground font-normal mt-0.5">{viewTemplate?.description || 'View Template'}</p>
              </div>
            </DialogTitle>
          </DialogHeader>
          <div className="flex-1 min-h-0 overflow-y-auto p-6 space-y-4">
            <div className="flex flex-wrap gap-2 mb-4">
              {viewTemplate?.is_system && <Badge className="cyber-badge-info">{translate("rulesPrompts:systemTemplates")}</Badge>}
              {viewTemplate?.is_default && <Badge className="cyber-badge-success">{translate("rulesPrompts:default")}</Badge>}
              <Badge className="cyber-badge-muted">{TEMPLATE_TYPES.find(t => t.value === viewTemplate?.template_type)?.label}</Badge>
              {viewTemplate?.is_active ? (
                <Badge className="cyber-badge-success">{translate("rulesPrompts:enabled")}</Badge>
              ) : (
                <Badge className="cyber-badge-muted">{translate("rulesPrompts:disabled")}</Badge>
              )}
            </div>

            <Tabs defaultValue="zh" className="w-full">
              <TabsList className="grid w-full grid-cols-2 bg-muted border border-border p-1 h-auto gap-1 rounded">
                <TabsTrigger value="zh" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase py-2 text-muted-foreground transition-all rounded-sm text-xs">
                  {translate("rulesPrompts:chinesePrompt")}
                </TabsTrigger>
                <TabsTrigger value="en" className="data-[state=active]:bg-primary data-[state=active]:text-primary-foreground font-mono font-bold uppercase py-2 text-muted-foreground transition-all rounded-sm text-xs">
                  {translate("rulesPrompts:englishPrompt")}
                </TabsTrigger>
              </TabsList>
              <TabsContent value="zh" className="mt-4">
                <div className="cyber-bg-elevated text-slate-800 dark:text-emerald-400 p-4 border border-border font-mono text-sm whitespace-pre-wrap max-h-[500px] overflow-y-auto rounded">
                  {viewTemplate?.content_zh || translate("rulesPrompts:noChineseContent")}
                </div>
              </TabsContent>
              <TabsContent value="en" className="mt-4">
                <div className="cyber-bg-elevated text-slate-800 dark:text-emerald-400 p-4 border border-border font-mono text-sm whitespace-pre-wrap max-h-[500px] overflow-y-auto rounded">
                  {viewTemplate?.content_en || '(No English content)'}
                </div>
              </TabsContent>
            </Tabs>
          </div>
          <DialogFooter className="flex-shrink-0 flex justify-end gap-3 px-6 py-4 bg-muted border-t border-border">
            <Button variant="outline" onClick={() => copyToClipboard(viewTemplate?.content_zh || viewTemplate?.content_en || '')} className="cyber-btn-outline">
              <Copy className="w-4 h-4 mr-2" />
              {translate("rulesPrompts:copyContent")}
            </Button>
            <Button variant="outline" onClick={() => { setShowViewDialog(false); if (viewTemplate) openTestDialog(viewTemplate); }} className="cyber-btn-outline">
              <Play className="w-4 h-4 mr-2" />
              {translate("common:test")}
            </Button>
            {!viewTemplate?.is_system && (
              <Button variant="outline" onClick={() => { setShowViewDialog(false); if (viewTemplate) openEditDialog(viewTemplate); }} className="cyber-btn-outline">
                <Edit className="w-4 h-4 mr-2" />
                {translate("common:edit")}
              </Button>
            )}
            <Button onClick={() => setShowViewDialog(false)} className="cyber-btn-primary">{translate("common:close")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
