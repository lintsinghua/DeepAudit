/**
 * Export Report Dialog
 * Cyberpunk Terminal Aesthetic
 */

import { useTranslation } from "react-i18next";
import { useState } from "react";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
    DialogFooter
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Label } from "@/components/ui/label";
import { FileCode, FileJson, FileText, Download, Loader2, Terminal } from "lucide-react";
import type { AuditTask, AuditIssue } from "@/shared/types";
import { exportToJSON, exportToMarkdown, exportToPDF } from "@/features/reports/services/reportExport";
import { toast } from "sonner";

interface ExportReportDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    task: AuditTask;
    issues: AuditIssue[];
}

type ExportFormat = "json" | "markdown" | "pdf";

export default function ExportReportDialog({
    open,
    onOpenChange,
    task,
    issues
}: ExportReportDialogProps) {
  const { t: translate } = useTranslation();
    const [selectedFormat, setSelectedFormat] = useState<ExportFormat>("pdf");
    const [isExporting, setIsExporting] = useState(false);

    const handleExport = async () => {
        setIsExporting(true);
        try {
            switch (selectedFormat) {
                case "json":
                    await exportToJSON(task, issues);
                    toast.success(translate("audit:jsonReportExported"));
                    break;
                case "markdown":
                    await exportToMarkdown(task, issues);
                    toast.success(translate("audit:markdownReportExported"));
                    break;
                case "pdf":
                    await exportToPDF(task, issues);
                    toast.success(translate("audit:pdfReportExported"));
                    break;
            }
            onOpenChange(false);
        } catch (error) {
            console.error("Could not export report:", error);
            toast.error(translate("common:couldNotExportReportTryAgain"));
        } finally {
            setIsExporting(false);
        }
    };

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="sm:max-w-[600px] max-h-[90dvh] overflow-y-auto cyber-dialog border-border">
                <DialogHeader>
                    <DialogTitle className="flex items-center gap-3 text-lg font-bold uppercase tracking-wider text-foreground">
                        <Download className="w-5 h-5 text-primary" />
                        {translate("common:exportAuditReport")}
                    </DialogTitle>
                    <DialogDescription className="text-muted-foreground font-mono text-xs">
                        {translate("audit:chooseAFormatToExportTheCompleteAuditResults")}
                    </DialogDescription>
                </DialogHeader>

                <div className="py-4">
                    <RadioGroup
                        value={selectedFormat}
                        onValueChange={(value) => setSelectedFormat(value as ExportFormat)}
                        className="space-y-4"
                    >
                        <div className="flex items-center space-x-3 p-4 border border-border rounded bg-muted/50 cursor-pointer hover:bg-muted">
                            <RadioGroupItem value="json" id="json" />
                            <Label htmlFor="json" className="flex items-center gap-3 cursor-pointer flex-1">
                                <FileJson className="w-5 h-5 text-amber-400" />
                                <div>
                                    <div className="font-bold text-foreground">{translate("audit:jsonFormat")}</div>
                                    <div className="text-xs text-muted-foreground">{translate("audit:structuredDataForProcessingAndIntegration")}</div>
                                </div>
                            </Label>
                        </div>
                        <div className="flex items-center space-x-3 p-4 border border-border rounded bg-muted/50 cursor-pointer hover:bg-muted">
                            <RadioGroupItem value="markdown" id="markdown" />
                            <Label htmlFor="markdown" className="flex items-center gap-3 cursor-pointer flex-1">
                                <FileCode className="w-5 h-5 text-sky-400" />
                                <div>
                                    <div className="font-bold text-foreground">{translate("audit:markdownFormat")}</div>
                                    <div className="text-xs text-muted-foreground">{translate("agent:editableDocument")}</div>
                                </div>
                            </Label>
                        </div>
                        <div className="flex items-center space-x-3 p-4 border border-border rounded bg-muted/50 cursor-pointer hover:bg-muted">
                            <RadioGroupItem value="pdf" id="pdf" />
                            <Label htmlFor="pdf" className="flex items-center gap-3 cursor-pointer flex-1">
                                <FileText className="w-5 h-5 text-rose-400" />
                                <div>
                                    <div className="font-bold text-foreground">{translate("audit:pdfFormat")}</div>
                                    <div className="text-xs text-muted-foreground">{translate("audit:formattedForPrintingAndSharing")}</div>
                                </div>
                            </Label>
                        </div>
                    </RadioGroup>

                    {/* 报告预览信息 */}
                    <div className="mt-6 border border-border rounded bg-muted/50">
                        <div className="px-4 py-2 border-b border-border bg-muted flex items-center gap-2">
                            <Terminal className="w-3 h-3 text-primary" />
                            <h4 className="font-bold text-foreground uppercase text-xs">{translate("audit:reportPreview")}</h4>
                        </div>
                        <div className="p-4 grid grid-cols-2 gap-3 text-xs font-mono">
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:projectName")}</span>
                                <span className="font-bold text-foreground">{task.project?.name || translate("common:unknown")}</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:qualityScore")}</span>
                                <span className="font-bold text-emerald-400">{task.quality_score.toFixed(1)}/100</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:filesScanned")}</span>
                                <span className="font-bold text-foreground">{task.scanned_files}/{task.total_files}</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:reportIssuesFound")}</span>
                                <span className="font-bold text-amber-400">{issues.length}</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:reportLinesOfCode")}</span>
                                <span className="font-bold text-foreground">{task.total_lines.toLocaleString()}</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:criticalIssues")}</span>
                                <span className="font-bold text-rose-400">
                                    {issues.filter(i => i.severity === "critical").length}
                                </span>
                            </div>
                        </div>
                    </div>
                </div>

                <DialogFooter className="border-t border-border pt-4">
                    <Button
                        variant="outline"
                        onClick={() => onOpenChange(false)}
                        disabled={isExporting}
                    >
                        {translate("common:cancel")}
                    </Button>
                    <Button
                        onClick={handleExport}
                        disabled={isExporting}
                    >
                        {isExporting ? (
                            <>
                                <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                                {translate("common:exporting")}
                            </>
                        ) : (
                            <>
                                <Download className="w-4 h-4 mr-2" />
                                {translate("common:exportReport")}
                            </>
                        )}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    );
}
