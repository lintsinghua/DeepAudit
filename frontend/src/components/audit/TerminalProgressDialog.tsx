/**
 * Terminal Progress Dialog
 * Cyberpunk Terminal Aesthetic
 */

import { uiLocale } from "@/i18n";
import { useTranslation } from "react-i18next";
import { useEffect, useRef, useState, useCallback } from "react";
import { Dialog, DialogOverlay, DialogPortal } from "@/components/ui/dialog";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Terminal, X as XIcon, Activity, Cpu, HardDrive, AlertTriangle, CheckCircle2 } from "lucide-react";
import { cn, calculateTaskProgress } from "@/shared/utils/utils";
import * as VisuallyHidden from "@radix-ui/react-visually-hidden";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { toast } from "sonner";
import type { ProjectSourceType } from "@/shared/types";
import { version } from "../../../package.json";

interface TerminalProgressDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    taskId: string | null;
    taskType: ProjectSourceType;
}

export function getTerminalTaskType(task?: {
    task_type?: string;
    project?: { source_type?: ProjectSourceType | null } | null;
} | null): ProjectSourceType | undefined {
    if (task?.task_type === "zip_upload" || task?.project?.source_type === "zip") return "zip";
    if (task?.task_type === "repository" || task?.project?.source_type === "repository") return "repository";
}

interface LogEntry {
    id: string;
    timestamp: string;
    message: string | ((source: ProjectSourceType) => string);
    values?: Record<string, string | number>;
    type: "info" | "success" | "error" | "warning";
}

export default function TerminalProgressDialog({
    open,
    onOpenChange,
    taskId,
    taskType
}: TerminalProgressDialogProps) {
    const { t: translate } = useTranslation();
    const [fetchedTaskType, setFetchedTaskType] = useState<ProjectSourceType>();
    const effectiveTaskType = fetchedTaskType ?? taskType;
    const [logs, setLogs] = useState<LogEntry[]>([]);
    const [isCompleted, setIsCompleted] = useState(false);
    const [isFailed, setIsFailed] = useState(false);
    const [isCancelled, setIsCancelled] = useState(false);
    const [currentTime, setCurrentTime] = useState(new Date().toLocaleTimeString(uiLocale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" }));
    const logsEndRef = useRef<HTMLDivElement>(null);
    const pollIntervalRef = useRef<number | null>(null);

    // Refs for state accessed in intervals/effects to avoid dependency cycles
    const logsRef = useRef<LogEntry[]>([]);
    const isCompletedRef = useRef(false);
    const isFailedRef = useRef(false);
    const isCancelledRef = useRef(false);

    // Sync refs with state
    useEffect(() => {
        logsRef.current = logs;
    }, [logs]);

    useEffect(() => {
        isCompletedRef.current = isCompleted;
    }, [isCompleted]);

    useEffect(() => {
        isFailedRef.current = isFailed;
    }, [isFailed]);

    useEffect(() => {
        isCancelledRef.current = isCancelled;
    }, [isCancelled]);

    // 添加日志条目
    const addLog = useCallback((message: LogEntry["message"], type: LogEntry["type"] = "info", values?: LogEntry["values"]) => {
        const timestamp = new Date().toLocaleTimeString(uiLocale(), {
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit"
        });
        const newLog = { id: Math.random().toString(36).substr(2, 9), timestamp, message, type, values };
        setLogs(prev => [...prev, newLog]);
    }, []);

    // 取消任务处理
    const handleCancel = async () => {
        if (!taskId) return;

        if (!confirm(translate("audit:cancelThisTaskResultsCollectedSoFarWillBe"))) {
            return;
        }

        try {
            const { api } = await import("@/shared/config/database");
            await api.cancelAuditTask(taskId);
            setIsCancelled(true);
            addLog("audit:warnUserCancelledTask", "warning");
            toast.success(translate("common:taskCancelled"));
        } catch (error) {
            console.error("Could not cancel task", error);
            toast.error(translate("audit:couldNotCancelRefreshTheTaskStatusAndTry"));
        }
    };

    // 自动滚动到底部
    // biome-ignore lint/correctness/useExhaustiveDependencies: We want to scroll when logs change
    useEffect(() => {
        logsEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }, [logs]);

    // 实时更新光标处的时间
    useEffect(() => {
        if (!open || isCompleted || isFailed || isCancelled) {
            return;
        }

        const timeInterval = setInterval(() => {
            setCurrentTime(new Date().toLocaleTimeString(uiLocale(), { hour: "2-digit", minute: "2-digit", second: "2-digit" }));
        }, 1000);

        return () => {
            clearInterval(timeInterval);
        };
    }, [open, isCompleted, isFailed, isCancelled]);

    // 轮询任务状态
    useEffect(() => {
        setFetchedTaskType(undefined);
        setLogs([]);
        logsRef.current = [];
        setIsCompleted(false);
        isCompletedRef.current = false;
        setIsFailed(false);
        isFailedRef.current = false;
        setIsCancelled(false);
        isCancelledRef.current = false;
        if (!open || !taskId) return;

        let active = true;
        addLog("audit:infoAuditTaskStarted", "info");
        addLog(`TASK_ID: ${taskId}`, "info");
        addLog(source => `TYPE: ${source === "zip" ? "ZIP_AUDIT" : "REPO_AUDIT"}`, "info");
        addLog("audit:waitInitializingAuditEnvironment", "info");

        let lastScannedFiles = 0;
        let lastIssuesCount = 0;
        let lastTotalLines = 0;
        let lastStatus = "";
        let _pollCount = 0;
        let hasDataChange = false;
        let isFirstPoll = true;

        // 开始轮询
        const pollTask = async () => {
            // 如果任务已完成或失败，停止轮询
            if (isCompletedRef.current || isFailedRef.current) {
                if (pollIntervalRef.current) {
                    clearInterval(pollIntervalRef.current);
                    pollIntervalRef.current = null;
                }
                return;
            }

            try {
                _pollCount++;
                hasDataChange = false;

                const requestStartTime = Date.now();

                // 使用 api.getAuditTaskById 获取任务状态
                const { api } = await import("@/shared/config/database");
                if (!active) return;
                const task = await api.getAuditTaskById(taskId);
                if (!active) return;

                const requestDuration = Date.now() - requestStartTime;

                if (!task) {
                    addLog("audit:errTaskNotFoundMs", "error", { requestDuration });
                    throw new Error(translate("audit:taskNotFound"));
                }
                setFetchedTaskType(getTerminalTaskType(task));

                // 检查是否有数据变化
                const statusChanged = task.status !== lastStatus;
                const filesChanged = task.scanned_files !== lastScannedFiles;
                const issuesChanged = task.issues_count !== lastIssuesCount;
                const linesChanged = task.total_lines !== lastTotalLines;

                hasDataChange = statusChanged || filesChanged || issuesChanged || linesChanged;

                // 标记首次轮询已完成
                if (isFirstPoll) {
                    isFirstPoll = false;
                }

                // 只在有变化时显示请求/响应信息（跳过 pending 状态）
                if (hasDataChange && task.status !== "pending") {
                    addLog("audit:netFetchingTaskStatus", "info");
                    addLog("audit:okStatusFilesIssuesMs", "success", { status: task.status, scanned_files: task.scanned_files, total_files: task.total_files, issues_count: task.issues_count, requestDuration });
                }

                // 更新上次状态
                if (statusChanged) {
                    lastStatus = task.status;
                }

                // 检查任务状态
                if (task.status === "pending") {
                    // 静默跳过 pending 状态，不显示任何日志
                } else if (task.status === "running") {
                    // 首次进入运行状态
                    if (statusChanged && !logsRef.current.some(log => log.message === "audit:scanScanningSourceFiles")) {
                        addLog("audit:scanScanningSourceFiles", "info");
                        if (task.project) {
                            addLog("audit:projProject", "info", { name: task.project.name });
                            if (task.branch_name) {
                                addLog("audit:brchBranch", "info", { branch_name: task.branch_name });
                            }
                        }
                    }

                    // 显示进度更新（仅在有变化时）
                    if (filesChanged && task.scanned_files > lastScannedFiles) {
                        const progress = calculateTaskProgress(task.scanned_files, task.total_files, task.status);
                        const filesProcessed = task.scanned_files - lastScannedFiles;
                        addLog("audit:progScannedFiles", "info", { value1: task.scanned_files || 0, value2: task.total_files || 0, progress, filesProcessed });
                        lastScannedFiles = task.scanned_files;
                    }

                    // 显示问题发现（仅在有变化时）
                    if (issuesChanged && task.issues_count > lastIssuesCount) {
                        const newIssues = task.issues_count - lastIssuesCount;
                        addLog("audit:warnNewIssuesTotal", "warning", { newIssues, issues_count: task.issues_count });
                        lastIssuesCount = task.issues_count;
                    }

                    // 显示代码行数（仅在有变化时）
                    if (linesChanged && task.total_lines > lastTotalLines) {
                        const newLines = task.total_lines - lastTotalLines;
                        addLog("audit:statAnalyzedLines", "info", { value1: task.total_lines.toLocaleString(), value2: newLines.toLocaleString() });
                        lastTotalLines = task.total_lines;
                    }
                } else if (task.status === "completed") {
                    // 任务完成
                    if (!isCompletedRef.current) {
                        addLog("", "info"); // 空行分隔
                        addLog("audit:doneCodeScanComplete", "success");
                        addLog("----------------------------------", "info");
                        addLog("audit:statAnalyzedFiles", "success", { scanned_files: task.scanned_files, total_files: task.total_files });
                        addLog("audit:statTotalLinesAnalyzed", "success", { value1: task.total_lines.toLocaleString() });
                        addLog("audit:rsltIssuesFound", task.issues_count > 0 ? "warning" : "success", { issues_count: task.issues_count });

                        // 解析问题类型分布
                        if (task.issues_count > 0) {
                            try {
                                const { api: apiImport } = await import("@/shared/config/database");
                                const issues = await apiImport.getAuditIssues(taskId);
                                if (!active) return;

                                const severityCounts = {
                                    critical: issues.filter(i => i.severity === 'critical').length,
                                    high: issues.filter(i => i.severity === 'high').length,
                                    medium: issues.filter(i => i.severity === 'medium').length,
                                    low: issues.filter(i => i.severity === 'low').length
                                };

                                if (severityCounts.critical > 0) {
                                    addLog("audit:critCritical", "error", { critical: severityCounts.critical });
                                }
                                if (severityCounts.high > 0) {
                                    addLog("audit:highHigh", "warning", { high: severityCounts.high });
                                }
                                if (severityCounts.medium > 0) {
                                    addLog("audit:medMedium", "warning", { medium: severityCounts.medium });
                                }
                                if (severityCounts.low > 0) {
                                    addLog("audit:lowLow", "info", { low: severityCounts.low });
                                }
                            } catch (_e) {
                                if (!active) return;
                                // 静默处理错误
                            }
                        }

                        addLog("audit:scorQualityScore100", "success", { value1: task.quality_score.toFixed(1) });
                        addLog("----------------------------------", "info");
                        addLog("audit:finAuditComplete", "success");

                        if (task.completed_at) {
                            const startTime = new Date(task.created_at).getTime();
                            const endTime = new Date(task.completed_at).getTime();
                            const duration = Math.round((endTime - startTime) / 1000);
                            addLog("audit:timeElapsedSeconds", "info", { duration });
                        }

                        setIsCompleted(true);
                        if (pollIntervalRef.current) {
                            clearInterval(pollIntervalRef.current);
                            pollIntervalRef.current = null;
                        }
                    }
                } else if (task.status === "cancelled") {
                    // 任务被取消
                    if (!isCancelledRef.current) {
                        addLog("", "info"); // 空行分隔
                        addLog("audit:stopUserCancelledTask", "warning");
                        addLog("----------------------------------", "warning");
                        addLog("audit:statFinalStatistics", "info");
                        addLog("audit:filesAnalyzed", "info", { scanned_files: task.scanned_files, total_files: task.total_files });
                        addLog("audit:issuesFound", "info", { issues_count: task.issues_count });
                        addLog("audit:linesOfCode", "info", { value1: task.total_lines.toLocaleString() });
                        addLog("----------------------------------", "warning");
                        addLog("audit:saveAnalysisResultsSavedToTheDatabase", "success");

                        setIsCancelled(true);
                        if (pollIntervalRef.current) {
                            clearInterval(pollIntervalRef.current);
                            pollIntervalRef.current = null;
                        }
                    }
                } else if (task.status === "failed") {
                    // 任务失败
                    if (!isFailedRef.current) {
                        addLog("", "info"); // 空行分隔
                        addLog("audit:failAuditTaskFailed", "error");
                        addLog("----------------------------------", "error");

                        addLog("audit:statFilesAnalyzed", "info", { scanned_files: task.scanned_files, total_files: task.total_files });
                        try {
                            const failure = JSON.parse(task.scan_config || "{}").failure;
                            if (typeof failure === "string") addLog(failure, "error");
                        } catch {
                            // Older tasks may have no structured scan configuration.
                        }
                        addLog("audit:logsSearchTheBackendContainerLogsForTaskId", "info", { taskId });

                        setIsFailed(true);
                        if (pollIntervalRef.current) {
                            clearInterval(pollIntervalRef.current);
                            pollIntervalRef.current = null;
                        }
                    }
                }
            } catch (error: unknown) {
                if (!active) return;
                const errorMessage = error instanceof Error ? error.message : translate("common:unknownError");
                addLog(`[ERR] ${errorMessage}`, "error");
                // 不中断轮询，继续尝试
            }
        };

        // 立即执行一次
        pollTask();

        // 设置定时轮询（每2秒）
        pollIntervalRef.current = window.setInterval(pollTask, 2000);

        // 清理函数
        return () => {
            active = false;
            if (pollIntervalRef.current) {
                clearInterval(pollIntervalRef.current);
                pollIntervalRef.current = null;
            }
        };
    }, [open, taskId, addLog]);

    // 获取日志颜色
    const getLogColor = (type: LogEntry["type"]) => {
        switch (type) {
            case "success":
                return "text-emerald-600 dark:text-emerald-400";
            case "error":
                return "text-rose-600 dark:text-rose-400";
            case "warning":
                return "text-amber-600 dark:text-amber-400";
            default:
                return "text-muted-foreground";
        }
    };

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogPortal>
                <DialogOverlay className="bg-black/50 dark:bg-black/85 backdrop-blur-md" />
                <DialogPrimitive.Content
                    className={cn(
                        "fixed left-[50%] top-[50%] z-50 translate-x-[-50%] translate-y-[-50%]",
                        "w-[95vw] max-w-[1000px] h-[85vh] max-h-[700px]",
                        "bg-white dark:bg-[#08090d] border border-slate-200 dark:border-[#1a2535] rounded overflow-hidden",
                        "shadow-xl dark:shadow-[0_0_60px_rgba(0,0,0,0.8),inset_0_1px_0_rgba(255,255,255,0.02)]",
                        "data-[state=open]:animate-in data-[state=closed]:animate-out",
                        "data-[state=closed]:fade-out-0 data-[state=open]:fade-in-0",
                        "data-[state=closed]:zoom-out-95 data-[state=open]:zoom-in-95",
                        "duration-300 font-mono"
                    )}
                    onPointerDownOutside={(e) => e.preventDefault()}
                    onInteractOutside={(e) => e.preventDefault()}
                >
                    <VisuallyHidden.Root>
                        <DialogPrimitive.Title>{translate("audit:auditProgress")}</DialogPrimitive.Title>
                        <DialogPrimitive.Description>
                            {translate("audit:liveProgressAndDetailsForThisCodeAudit")}
                        </DialogPrimitive.Description>
                    </VisuallyHidden.Root>

                    {/* Scanline overlay - only in dark mode */}
                    <div className="absolute inset-0 pointer-events-none z-20 opacity-0 dark:opacity-30"
                        style={{
                            backgroundImage: "repeating-linear-gradient(0deg, transparent, transparent 2px, rgba(0,0,0,0.1) 2px, rgba(0,0,0,0.1) 4px)",
                        }}
                    />

                    {/* Header */}
                    <div className="flex items-center justify-between px-4 py-3 bg-slate-50 dark:bg-[#0a0d14] border-b border-slate-200 dark:border-[#1a2535]">
                        <div className="flex items-center gap-3">
                            <Terminal className="w-5 h-5 text-primary" />
                            <div>
                                <span className="text-lg font-bold uppercase tracking-[0.15em] text-slate-800 dark:text-[#f0e6d3]">AUDIT_TERMINAL</span>
                                <span className="text-xs text-slate-500 dark:text-[#5a6577] ml-2 tracking-wider">v{version}</span>
                            </div>
                        </div>

                        <div className="flex items-center gap-4">
                            {/* 状态指示灯 */}
                            <div className="flex items-center gap-2.5 px-3 py-1.5 bg-slate-100 dark:bg-[#060810] rounded border border-slate-200 dark:border-[#1a2535]">
                                <div className={`w-2.5 h-2.5 rounded-full transition-all duration-300 ${!isCompleted && !isFailed && !isCancelled
                                    ? 'bg-emerald-500 dark:bg-[#3dd68c] shadow-[0_0_10px_rgba(61,214,140,0.7)] animate-pulse'
                                    : 'bg-slate-300 dark:bg-[#3a4555]'}`} />
                                <div className={`w-2.5 h-2.5 rounded-full transition-all duration-300 ${isFailed
                                    ? 'bg-rose-500 dark:bg-[#f87171] shadow-[0_0_10px_rgba(248,113,113,0.7)]'
                                    : 'bg-slate-300 dark:bg-[#3a4555]'}`} />
                                <div className={`w-2.5 h-2.5 rounded-full transition-all duration-300 ${isCompleted
                                    ? 'bg-cyan-500 dark:bg-[#22d3ee] shadow-[0_0_10px_rgba(34,211,238,0.7)]'
                                    : 'bg-slate-300 dark:bg-[#3a4555]'}`} />
                            </div>

                            <button
                                type="button"
                                className="w-8 h-8 flex items-center justify-center hover:bg-rose-100 dark:hover:bg-[#e53935]/20 rounded transition-all duration-200 group"
                                onClick={() => onOpenChange(false)}
                            >
                                <XIcon className="w-5 h-5 text-slate-500 dark:text-[#6a7587] group-hover:text-rose-500 dark:group-hover:text-[#f87171] transition-colors" />
                            </button>
                        </div>
                    </div>

                    {/* Main Content */}
                    <div className="flex h-[calc(100%-56px)]">
                        {/* Left Sidebar - Task Info */}
                        <div className="w-48 p-4 border-r border-slate-200 dark:border-[#1a2535] bg-slate-50 dark:bg-[#060810] flex flex-col gap-4">
                            <div className="space-y-1.5">
                                <div className="text-xs font-bold text-slate-500 dark:text-[#5a6577] uppercase tracking-[0.15em]">{translate("common:uiTaskID")}</div>
                                <div className="text-xs font-mono text-primary truncate bg-white dark:bg-[#0d111a] p-2.5 rounded border border-slate-200 dark:border-[#1a2535]">
                                    {taskId?.slice(0, 8)}...
                                </div>
                            </div>

                            <div className="space-y-1.5">
                                <div className="text-xs font-bold text-slate-500 dark:text-[#5a6577] uppercase tracking-[0.15em]">{translate("common:uiType")}</div>
                                <div className="flex items-center gap-2 bg-white dark:bg-[#0d111a] p-2.5 rounded border border-slate-200 dark:border-[#1a2535]">
                                    {effectiveTaskType === 'repository'
                                        ? <Cpu className="w-3.5 h-3.5 text-cyan-600 dark:text-[#22d3ee]" />
                                        : <HardDrive className="w-3.5 h-3.5 text-amber-600 dark:text-[#fbbf24]" />}
                                    <span className="text-xs font-bold text-slate-700 dark:text-[#d0d8e8] uppercase tracking-wider">{effectiveTaskType.toUpperCase()}</span>
                                </div>
                            </div>

                            <div className="flex-1" />

                            {/* Status Badge */}
                            <div className="space-y-2">
                                <div className="text-xs font-bold text-slate-500 dark:text-[#5a6577] uppercase tracking-[0.15em]">{translate("common:uiStatus")}</div>
                                {isCancelled ? (
                                    <Badge className="w-full justify-center cyber-badge-warning">CANCELLED</Badge>
                                ) : isCompleted ? (
                                    <Badge className="w-full justify-center cyber-badge-success">COMPLETED</Badge>
                                ) : isFailed ? (
                                    <Badge className="w-full justify-center cyber-badge-danger">FAILED</Badge>
                                ) : (
                                    <Badge className="w-full justify-center cyber-badge-info animate-pulse">RUNNING</Badge>
                                )}
                            </div>
                        </div>

                        {/* Terminal Screen */}
                        <div className="flex-1 flex flex-col">
                            {/* Terminal Output */}
                            <div className="flex-1 bg-slate-100 dark:bg-[#050608] p-4 overflow-y-auto font-mono text-sm custom-scrollbar relative">
                                {/* Grid background - only in dark mode */}
                                <div className="absolute inset-0 cyber-grid-subtle pointer-events-none opacity-0 dark:opacity-40" />

                                <div className="relative z-10 space-y-0.5 pb-10">
                                    {logs.map((log) => (
                                        <div key={log.id} className="flex items-start gap-3 hover:bg-slate-200/50 dark:hover:bg-[#ffffff]/[0.03] px-2 py-0.5 transition-colors group rounded">
                                            <span className="text-slate-500 dark:text-[#4a5565] text-xs flex-shrink-0 w-20 font-mono">
                                                {log.timestamp}
                                            </span>
                                            <span className={`${getLogColor(log.type)} flex-1 font-mono text-sm`}>
                                                {typeof log.message === "function" ? log.message(effectiveTaskType) :
                                                    log.message.startsWith("audit:") ? translate(log.message, log.values) : log.message}
                                            </span>
                                        </div>
                                    ))}

                                    {!isCompleted && !isFailed && !isCancelled && (
                                        <div className="flex items-center gap-3 mt-4 px-2">
                                            <span className="text-slate-500 dark:text-[#4a5565] text-xs w-20 font-mono">{currentTime}</span>
                                            <span className="text-primary animate-pulse font-bold">_</span>
                                        </div>
                                    )}
                                    <div ref={logsEndRef} />
                                </div>
                            </div>

                            {/* Bottom Controls */}
                            <div className="h-14 px-4 border-t border-slate-200 dark:border-[#1a2535] bg-slate-50 dark:bg-[#0a0d14]/95 flex items-center justify-between">
                                <div className="flex items-center gap-2 text-xs text-slate-600 dark:text-[#6a7587] font-mono tracking-wide">
                                    <Activity className="w-3.5 h-3.5" />
                                    <span>
                                        {isCompleted ? "TASK COMPLETED" : isFailed ? "TASK FAILED" : isCancelled ? "TASK CANCELLED" : "EXECUTING..."}
                                    </span>
                                </div>

                                <div className="flex items-center gap-3">
                                    {!isCompleted && !isFailed && !isCancelled && (
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            onClick={handleCancel}
                                            className="h-8 bg-transparent border-amber-500/40 text-amber-600 dark:text-[#fbbf24] hover:bg-amber-50 dark:hover:bg-[#fbbf24]/10 hover:border-amber-500/60 font-mono uppercase tracking-wider text-xs"
                                        >
                                            <AlertTriangle className="w-3 h-3 mr-1.5" />
                                            {translate("audit:cancelTask")}
                                        </Button>
                                    )}

                                    {isFailed && (
                                        <Button
                                            size="sm"
                                            variant="outline"
                                            onClick={() => window.open(`/tasks/${taskId}`, '_blank', 'noopener')}
                                            className="h-8 bg-transparent border-slate-300 dark:border-[#6a7587]/40 text-slate-600 dark:text-[#a8b0c0] hover:bg-slate-100 dark:hover:bg-[#1a2030]/50 hover:border-slate-400 dark:hover:border-[#6a7587]/60 font-mono uppercase tracking-wider text-xs"
                                        >
                                            <Activity className="w-3 h-3 mr-1.5" />
                                            {translate("audit:viewTaskDetails")}
                                        </Button>
                                    )}

                                    {(isCompleted || isFailed || isCancelled) && (
                                        <Button
                                            size="sm"
                                            onClick={() => onOpenChange(false)}
                                            className="h-8 cyber-btn-primary font-mono uppercase tracking-wider text-xs"
                                        >
                                            <CheckCircle2 className="w-3 h-3 mr-1.5" />
                                            {translate("audit:confirm")}
                                        </Button>
                                    )}
                                </div>
                            </div>
                        </div>
                    </div>
                </DialogPrimitive.Content>
            </DialogPortal>
        </Dialog>
    );
}
