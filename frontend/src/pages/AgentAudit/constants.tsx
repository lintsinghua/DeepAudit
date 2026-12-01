/**
 * Agent Audit Constants
 * Shared constants for the Agent Audit page
 * Cassette Futurism / Terminal Retro aesthetic
 * Enhanced color palette for better visibility
 */

import {
  Brain, Wrench, Target, Bug, Zap, Terminal,
  AlertTriangle, CircleAlert, Layers3, ClipboardList, MessageSquare, Shield, ShieldCheck
} from "lucide-react";

// ============ Severity Colors (Enhanced contrast) ============

export const SEVERITY_COLORS: Record<string, string> = {
  critical: "text-rose-700 dark:text-rose-300 bg-rose-500/20 border border-rose-500/40",
  high: "text-orange-700 dark:text-orange-300 bg-orange-500/20 border border-orange-500/40",
  medium: "text-amber-700 dark:text-amber-300 bg-amber-500/20 border border-amber-500/40",
  low: "text-sky-700 dark:text-sky-300 bg-sky-500/20 border border-sky-500/40",
  info: "text-foreground bg-muted/20 border border-border",
};

// ============ Log Type Configurations (Enhanced colors) ============

export const LOG_TYPE_CONFIG = {
  THINK:  { icon: Brain,         card: "border-violet-500/25 border-l-violet-500 bg-violet-500/5 text-violet-700 dark:text-violet-300" },
  OUTPUT: { icon: MessageSquare, card: "border-violet-500/25 border-l-violet-500 bg-violet-500/5 text-violet-700 dark:text-violet-300" },
  TOOL:   { icon: Wrench,        card: "border-amber-500/25 border-l-amber-500 bg-amber-500/5 text-amber-700 dark:text-amber-300" },
  PHASE:  { icon: Target,        card: "border-teal-500/25 border-l-teal-500 bg-teal-500/5 text-teal-700 dark:text-teal-300" },
  AGENT:  { icon: Zap,           card: "border-sky-500/25 border-l-sky-500 bg-sky-500/5 text-sky-700 dark:text-sky-300" },
  VULN:   { icon: Bug,           card: "border-rose-500/35 border-l-rose-500 bg-rose-500/10 text-rose-700 dark:text-rose-300" },
  CRITIC: { icon: Shield,        card: "border-cyan-500/30 border-l-cyan-500 bg-cyan-500/5 text-cyan-700 dark:text-cyan-300" },
  VERIFY: { icon: ShieldCheck,   card: "border-emerald-500/30 border-l-emerald-500 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300" },
  SLICE:  { icon: Layers3,       card: "border-indigo-500/25 border-l-indigo-500 bg-indigo-500/5 text-indigo-700 dark:text-indigo-300" },
  BOARD:  { icon: ClipboardList, card: "border-teal-500/25 border-l-teal-500 bg-teal-500/5 text-teal-700 dark:text-teal-300" },
  INFO:   { icon: Terminal,      card: "border-border border-l-muted-foreground bg-card text-muted-foreground" },
  WARN:   { icon: AlertTriangle, card: "border-amber-500/30 border-l-amber-500 bg-amber-500/10 text-amber-700 dark:text-amber-300" },
  ERROR:  { icon: CircleAlert,   card: "border-red-500/35 border-l-red-500 bg-red-500/10 text-red-700 dark:text-red-300" },
};
