/**
 * Instant Export Dialog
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
import { FileJson, FileText, Download, Loader2, Terminal, AlertTriangle } from "lucide-react";
import type { CodeAnalysisResult } from "@/shared/types";
import { exportInstantToPDF, exportInstantToJSON } from "@/features/reports/services/reportExport";
import { toast } from "sonner";

interface InstantExportDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    analysisId: string | null;  // 数据库中的记录 ID
    analysisResult: CodeAnalysisResult;
    language: string;
    analysisTime: number;
}

type ExportFormat = "json" | "pdf";

export default function InstantExportDialog({
    open,
    onOpenChange,
    analysisId,
    analysisResult,
    language,
    analysisTime
}: InstantExportDialogProps) {
  const { t: translate } = useTranslation();
    const [selectedFormat, setSelectedFormat] = useState<ExportFormat>("pdf");
    const [isExporting, setIsExporting] = useState(false);

    const handleExport = async () => {
        setIsExporting(true);
        try {
            switch (selectedFormat) {
                case "json":
                    exportInstantToJSON(analysisResult, language, analysisTime);
                    toast.success(translate("audit:jsonReportExported"));
                    break;
                case "pdf":
                    if (!analysisId) {
                        toast.error(translate("audit:saveTheAnalysisToHistoryFirst"));
                        return;
                    }
                    await exportInstantToPDF(analysisId, language);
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

    const isPdfDisabled = !analysisId;

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="sm:max-w-[600px] cyber-dialog border-border">
                <DialogHeader>
                    <DialogTitle className="flex items-center gap-3 text-lg font-bold uppercase tracking-wider text-foreground">
                        <Download className="w-5 h-5 text-primary" />
                        {translate("audit:exportAnalysisReport")}
                    </DialogTitle>
                    <DialogDescription className="text-muted-foreground font-mono text-xs">
                        {translate("audit:chooseAFormatToExportTheAnalysisResults")}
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
                        <div className={`flex items-center space-x-3 p-4 border border-border rounded bg-muted/50 ${isPdfDisabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer hover:bg-muted'}`}>
                            <RadioGroupItem value="pdf" id="pdf" disabled={isPdfDisabled} />
                            <Label htmlFor="pdf" className={`flex items-center gap-3 flex-1 ${isPdfDisabled ? 'cursor-not-allowed' : 'cursor-pointer'}`}>
                                <FileText className="w-5 h-5 text-rose-400" />
                                <div>
                                    <div className="font-bold text-foreground">{translate("audit:pdfFormat")}</div>
                                    <div className="text-xs text-muted-foreground">
                                        {isPdfDisabled && <AlertTriangle className="w-3 h-3 inline mr-1 text-amber-500" />}
                                        {isPdfDisabled ? translate("audit:saveToHistoryFirst") : translate("audit:formattedForPrintingAndSharing")}
                                    </div>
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
                                <span className="text-muted-foreground">{translate("audit:language")}</span>
                                <span className="font-bold text-sky-400">{language.toUpperCase()}</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:qualityScore")}</span>
                                <span className="font-bold text-emerald-400">{(analysisResult.quality_score ?? 0).toFixed(1)}/100</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:reportIssuesFound")}</span>
                                <span className="font-bold text-amber-400">{analysisResult.issues?.length ?? 0}</span>
                            </div>
                            <div className="flex items-center justify-between border-b border-border pb-2">
                                <span className="text-muted-foreground">{translate("audit:analysisDuration")}</span>
                                <span className="font-bold text-foreground">{(analysisTime ?? 0).toFixed(2)}s</span>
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
                        disabled={isExporting || (selectedFormat === "pdf" && !analysisId)}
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
