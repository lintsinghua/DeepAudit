/**
 * Splash Screen Component
 * Classic cyberpunk terminal aesthetic upgraded for DeepAudit v4.0.0
 */

import { useState, useEffect, useRef, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import { Shield, Zap, ClipboardList } from "lucide-react";
import { version } from "../../../../package.json";

interface SplashScreenProps {
  onComplete: () => void;
}

const BOOT_SEQUENCE = [
  { text: `[INIT] Loading DeepAudit Core v${version}...`, delay: 0, type: "init" },
  { text: "[INDEX] Deterministic Code Intelligence (Tree-sitter / FTS5 / Call Graph)", delay: 200, type: "index" },
  { text: "[SAST] Offline Security Suite & HardGate Validator", delay: 400, type: "sast" },
  { text: "[SYNC] 6-Phase Adversarial Multi-Agent Engine", delay: 600, type: "sync" },
  { text: "[READY] System Online", delay: 800, type: "ready" },
] as const;

const HELP_TEXT = `
Available commands:
  audit, start, scan  - Start a new Agent security audit
  tasks               - View all audit tasks
  help                - Show this help message
  clear               - Clear terminal

Type 'audit' and press Enter, or click the 'audit' badge above.
`;

const HEX_TOKENS = [
  "4A9F2C01", "D3E8A710", "00FF6B2C", "7C4B91E2",
  "91A0E3F8", "B6C1409D", "2F88D4A5", "E109C7B3",
];

type BootEntry = { text: string; type: (typeof BOOT_SEQUENCE)[number]["type"] };

export function SplashScreen({ onComplete }: SplashScreenProps) {
  const navigate = useNavigate();
  const [bootLogs, setBootLogs] = useState<BootEntry[]>([]);
  const [showLogo, setShowLogo] = useState(false);
  const [bootComplete, setBootComplete] = useState(false);
  const [commandHistory, setCommandHistory] = useState<Array<{ input: string; output?: string; isError?: boolean }>>([]);
  const [currentInput, setCurrentInput] = useState("");
  const [cursorBlink, setCursorBlink] = useState(true);

  const inputRef = useRef<HTMLInputElement>(null);
  const terminalRef = useRef<HTMLDivElement>(null);
  const onCompleteRef = useRef(onComplete);

  useEffect(() => {
    onCompleteRef.current = onComplete;
  }, [onComplete]);

  useEffect(() => {
    const timers: ReturnType<typeof setTimeout>[] = [];
    setBootLogs([]);
    setShowLogo(false);
    setBootComplete(false);

    timers.push(setTimeout(() => setShowLogo(true), 100));

    BOOT_SEQUENCE.forEach(({ text, delay, type }) => {
      timers.push(
        setTimeout(() => {
          setBootLogs((prev) => [...prev, { text, type }]);
        }, delay + 400)
      );
    });

    timers.push(setTimeout(() => setBootComplete(true), 1200));

    return () => {
      timers.forEach(clearTimeout);
    };
  }, []);

  useEffect(() => {
    const interval = setInterval(() => setCursorBlink((b) => !b), 530);
    return () => clearInterval(interval);
  }, []);

  useEffect(() => {
    if (terminalRef.current) {
      terminalRef.current.scrollTop = terminalRef.current.scrollHeight;
    }
  }, [bootLogs, commandHistory]);

  useEffect(() => {
    if (bootComplete && inputRef.current) {
      inputRef.current.focus();
    }
  }, [bootComplete]);

  const executeCommand = useCallback(
    (cmd: string) => {
      const trimmedCmd = cmd.trim().toLowerCase();
      if (!trimmedCmd) return;

      if (trimmedCmd === "audit" || trimmedCmd === "start" || trimmedCmd === "scan") {
        setCommandHistory((prev) => [
          ...prev,
          { input: cmd, output: "Initializing audit configuration..." },
        ]);
        setTimeout(() => {
          onCompleteRef.current();
        }, 350);
        return;
      }

      if (trimmedCmd === "tasks" || trimmedCmd === "recent") {
        setCommandHistory((prev) => [
          ...prev,
          { input: cmd, output: "Opening audit task history..." },
        ]);
        setTimeout(() => {
          navigate("/audit-tasks");
        }, 250);
        return;
      }

      if (trimmedCmd === "help") {
        setCommandHistory((prev) => [
          ...prev,
          { input: cmd, output: HELP_TEXT },
        ]);
        return;
      }

      if (trimmedCmd === "clear") {
        setCommandHistory([]);
        setBootLogs([]);
        return;
      }

      setCommandHistory((prev) => [
        ...prev,
        {
          input: cmd,
          output: `Command not found: ${trimmedCmd}. Type 'help' for available commands.`,
          isError: true,
        },
      ]);
    },
    [navigate]
  );

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      executeCommand(currentInput);
      setCurrentInput("");
    }
  };

  const handleTerminalClick = () => {
    if (inputRef.current) {
      inputRef.current.focus();
    }
  };

  return (
    <div className="h-screen bg-gray-100 dark:bg-black flex flex-col overflow-hidden relative cyber-splash">
      {/* Gradient background - light/dark adaptive */}
      <div className="absolute inset-0 bg-gradient-to-br from-gray-50 via-gray-100 to-gray-200 dark:from-black dark:via-gray-950 dark:to-black pointer-events-none" />

      {/* Animated cyber grid - adaptive opacity */}
      <div className="absolute inset-0 cyber-grid opacity-20 dark:opacity-30 pointer-events-none" />

      {/* Horizontal scan line animation - dark mode only */}
      <div className="absolute inset-0 pointer-events-none z-20 overflow-hidden hidden dark:block">
        <div className="scan-line" />
      </div>

      {/* CRT screen effect - dark mode only */}
      <div className="absolute inset-0 pointer-events-none z-10 crt-effect hidden dark:block" />

      {/* Glitch overlay - dark mode only */}
      <div className="absolute inset-0 pointer-events-none z-15 glitch-overlay hidden dark:block" />

      {/* Vignette effect - light mode only */}
      <div
        className="absolute inset-0 pointer-events-none z-10 dark:hidden"
        style={{
          background: "radial-gradient(ellipse at center, transparent 0%, transparent 50%, rgba(0,0,0,0.15) 100%)",
        }}
      />
      {/* Vignette effect - dark mode only */}
      <div
        className="absolute inset-0 pointer-events-none z-10 hidden dark:block"
        style={{
          background: "radial-gradient(ellipse at center, transparent 0%, transparent 40%, rgba(0,0,0,0.7) 100%)",
        }}
      />

      {/* Animated data streams - dark mode only */}
      <div className="hidden dark:block">
        <div className="absolute left-4 top-0 bottom-0 w-px overflow-hidden pointer-events-none z-20">
          <div className="data-stream" />
        </div>
        <div className="absolute left-8 top-0 bottom-0 w-px overflow-hidden pointer-events-none z-20">
          <div className="data-stream" style={{ animationDelay: "0.5s" }} />
        </div>
        <div className="absolute right-4 top-0 bottom-0 w-px overflow-hidden pointer-events-none z-20">
          <div className="data-stream" style={{ animationDelay: "1s" }} />
        </div>
        <div className="absolute right-8 top-0 bottom-0 w-px overflow-hidden pointer-events-none z-20">
          <div className="data-stream" style={{ animationDelay: "1.5s" }} />
        </div>
      </div>

      {/* Floating hex codes - dark mode only */}
      <div className="absolute inset-0 pointer-events-none z-5 overflow-hidden hidden dark:block">
        {HEX_TOKENS.map((token, i) => (
          <div
            key={token}
            className="hex-float text-primary/20 text-xs font-mono"
            style={{
              left: `${10 + i * 12}%`,
              animationDelay: `${i * 0.7}s`,
            }}
          >
            {token}
          </div>
        ))}
      </div>

      {/* Geometric accent lines - adaptive */}
      <div className="absolute top-0 left-0 w-32 dark:w-48 h-px bg-gradient-to-r from-primary/60 dark:from-primary via-primary/30 dark:via-primary/50 to-transparent pointer-events-none z-30" />
      <div className="absolute top-0 left-0 w-px h-32 dark:h-48 bg-gradient-to-b from-primary/60 dark:from-primary via-primary/30 dark:via-primary/50 to-transparent pointer-events-none z-30" />
      <div className="absolute bottom-0 right-0 w-32 dark:w-48 h-px bg-gradient-to-l from-primary/60 dark:from-primary via-primary/30 dark:via-primary/50 to-transparent pointer-events-none z-30" />
      <div className="absolute bottom-0 right-0 w-px h-32 dark:h-48 bg-gradient-to-t from-primary/60 dark:from-primary via-primary/30 dark:via-primary/50 to-transparent pointer-events-none z-30" />

      {/* Top HUD metadata */}
      <div className="relative z-30 flex items-center justify-between px-6 pt-4 text-[11px] font-mono text-muted-foreground/70 pointer-events-none select-none">
        <div>
          <div>SYS.VERSION: {version}</div>
          <div>MODE: INTERACTIVE</div>
        </div>
        <div className="text-right">
          <div>ENGINE: 6-PHASE</div>
          <div>STATUS: READY</div>
        </div>
      </div>

      {/* Main content */}
      <div className="flex-1 flex items-center justify-center p-4 relative z-30">
        <div className="w-full max-w-2xl">
          {/* Logo with adaptive styling */}
          <div className={`text-center mb-10 transition-all duration-1000 ${showLogo ? "opacity-100 translate-y-0" : "opacity-0 -translate-y-8"}`}>
            <div className="logo-glitch relative inline-block">
              <div className="text-5xl sm:text-6xl md:text-7xl font-bold tracking-wider mb-3 font-mono relative logo-text">
                <span className="text-primary">DEEP</span>
                <span className="text-gray-800 dark:text-white">AUDIT</span>
              </div>
              <div className="glitch-layer glitch-layer-1 text-5xl sm:text-6xl md:text-7xl font-bold tracking-wider font-mono absolute top-0 left-0 w-full opacity-0 dark:opacity-0">
                <span className="text-cyan-500">DEEP</span>
                <span className="text-white">AUDIT</span>
              </div>
              <div className="glitch-layer glitch-layer-2 text-5xl sm:text-6xl md:text-7xl font-bold tracking-wider font-mono absolute top-0 left-0 w-full opacity-0 dark:opacity-0">
                <span className="text-red-500">DEEP</span>
                <span className="text-white">AUDIT</span>
              </div>
            </div>
            {/* Subtitle */}
            <div className="flex items-center justify-center gap-3 text-gray-500 dark:text-gray-400 text-sm tracking-[0.3em] uppercase mt-4">
              <div className="w-12 h-px bg-gradient-to-r from-transparent via-primary/40 dark:via-cyan-500/50 to-transparent" />
              <Shield className="w-4 h-4 text-primary/70 dark:text-cyan-500/70" />
              <span className="text-slate-600 dark:text-foreground">Autonomous Security Agent</span>
              <Shield className="w-4 h-4 text-primary/70 dark:text-cyan-500/70" />
              <div className="w-12 h-px bg-gradient-to-r from-transparent via-primary/40 dark:via-cyan-500/50 to-transparent" />
            </div>
            {/* Version tag */}
            <div className="mt-2 text-[11px] font-mono text-primary/90 dark:text-primary/70 font-medium tracking-widest">
              [ v{version} // 6-PHASE_AGENT_CORE ]
            </div>
          </div>

          {/* Terminal window */}
          <div
            className="relative rounded-xl overflow-hidden bg-white dark:bg-transparent border border-gray-200 dark:border-transparent shadow-xl dark:shadow-none"
            onClick={handleTerminalClick}
          >
            {/* Terminal border glow - dark mode only */}
            <div className="absolute inset-0 rounded-xl border border-primary/30 pointer-events-none hidden dark:block" />
            <div className="absolute inset-0 rounded-xl shadow-[0_0_30px_rgba(255,107,44,0.2),inset_0_0_30px_rgba(0,0,0,0.5)] pointer-events-none hidden dark:block" />

            {/* Terminal header */}
            <div className="relative flex items-center gap-3 px-4 py-2.5 bg-gray-100 dark:bg-gray-950 border-b border-gray-200 dark:border-primary/20">
              <div className="flex items-center gap-2">
                <div className="w-3 h-3 rounded-full bg-red-400 dark:bg-red-500 dark:shadow-[0_0_10px_rgba(239,68,68,0.8)]" />
                <div className="w-3 h-3 rounded-full bg-yellow-400 dark:bg-yellow-500 dark:shadow-[0_0_10px_rgba(234,179,8,0.8)]" />
                <div className="w-3 h-3 rounded-full bg-green-400 dark:bg-green-500 dark:shadow-[0_0_10px_rgba(34,197,94,0.8)]" />
              </div>
              <div className="flex-1 flex items-center justify-center gap-2">
                <span className="text-primary/60 text-xs">▶</span>
                <span className="text-xs text-gray-500 dark:text-gray-400 font-mono tracking-[0.15em] uppercase">
                  root@deepaudit:~#
                </span>
                <span className="w-2 h-4 bg-primary/80 animate-pulse" />
              </div>
              <div className="flex items-center gap-1.5">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse dark:shadow-[0_0_6px_rgba(52,211,153,0.8)]" />
                <span className="text-[10px] text-emerald-600 dark:text-emerald-500/80 font-mono">LIVE</span>
              </div>
            </div>

            {/* Terminal content */}
            <div
              ref={terminalRef}
              className="relative p-5 font-mono text-sm h-80 overflow-y-auto custom-scrollbar bg-gray-50 dark:bg-gray-950/95"
            >
              {/* Boot logs */}
              {bootLogs.map((entry, i) => (
                <div
                  key={`boot-${entry.type}`}
                  className={`mb-2 flex items-center gap-2 ${
                    entry.type === "ready" ? "text-emerald-700 dark:text-emerald-400" :
                    entry.type === "init" ? "text-primary" :
                    entry.type === "index" ? "text-violet-700 dark:text-violet-400" :
                    entry.type === "sast" ? "text-amber-700 dark:text-amber-400" :
                    entry.type === "sync" ? "text-cyan-700 dark:text-cyan-400" :
                    "text-gray-500"
                  }`}
                  style={{
                    animation: "fadeSlideIn 0.3s ease-out",
                    animationFillMode: "both",
                    animationDelay: `${i * 0.08}s`,
                  }}
                >
                  <span className="text-emerald-600 dark:text-emerald-500/60">$</span>
                  <span
                    className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                      entry.type === "ready" ? "bg-emerald-500 dark:shadow-[0_0_8px_rgba(52,211,153,0.8)]" :
                      entry.type === "init" ? "bg-primary dark:shadow-[0_0_8px_rgba(255,107,44,0.8)]" :
                      entry.type === "index" ? "bg-violet-500 dark:shadow-[0_0_8px_rgba(167,139,250,0.8)]" :
                      entry.type === "sast" ? "bg-amber-500 dark:shadow-[0_0_8px_rgba(251,191,36,0.8)]" :
                      entry.type === "sync" ? "bg-cyan-500 dark:shadow-[0_0_8px_rgba(34,211,238,0.8)]" :
                      "bg-gray-400 dark:bg-gray-600"
                    }`}
                  />
                  <span>{entry.text}</span>
                </div>
              ))}

              {/* Welcome message */}
              {bootComplete && (
                <div className="mt-5 mb-4 pt-4 border-t border-gray-200 dark:border-primary/20">
                  <div className="flex items-center gap-2 text-primary mb-2">
                    <Zap className="w-4 h-4 text-cyan-600 dark:text-cyan-400" />
                    <span className="font-semibold text-cyan-600 dark:text-cyan-400">// SYSTEM READY</span>
                  </div>
                  <div className="text-gray-600 dark:text-gray-400 text-sm pl-6 flex flex-wrap items-center gap-1.5">
                    <span>Execute or click</span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onCompleteRef.current();
                      }}
                      className="text-emerald-600 dark:text-emerald-400 font-bold px-2 py-0.5 bg-emerald-500/10 dark:bg-emerald-500/20 border border-emerald-500/40 rounded hover:bg-emerald-500/25 transition-colors cursor-pointer"
                    >
                      &apos;audit&apos;
                    </button>
                    <span>to initialize security scan protocol</span>
                  </div>
                  <div className="text-slate-600 dark:text-gray-400 text-xs pl-6 mt-1.5">
                    [ Type &apos;help&apos; for commands, or &apos;tasks&apos; for recent audits ]
                  </div>
                </div>
              )}

              {/* Command history */}
              {commandHistory.map((entry, i) => (
                <div key={`cmd-${i}`} className="mb-2">
                  <div className="flex items-center gap-2 text-foreground">
                    <span className="text-emerald-500">$</span>
                    <span>{entry.input}</span>
                  </div>
                  {entry.output && (
                    <div
                      className={`ml-4 mt-1 whitespace-pre-wrap text-xs ${
                        entry.isError ? "text-red-600 dark:text-red-400" : "text-muted-foreground"
                      }`}
                    >
                      {entry.output}
                    </div>
                  )}
                </div>
              ))}

              {/* Current input line */}
              {bootComplete && (
                <div className="flex items-center gap-2 text-foreground">
                  <span className="text-emerald-500">$</span>
                  <div className="flex-1 relative">
                    <input
                      ref={inputRef}
                      type="text"
                      value={currentInput}
                      onChange={(e) => setCurrentInput(e.target.value)}
                      onKeyDown={handleKeyDown}
                      aria-label="Terminal command input"
                      className="absolute inset-0 w-full bg-transparent text-transparent outline-none border-none"
                      style={{ caretColor: "transparent" }}
                      spellCheck={false}
                      autoComplete="off"
                      autoFocus
                    />
                    <span className="text-foreground">{currentInput}</span>
                    <span
                      className={`inline-block w-2 h-4 bg-emerald-400 ml-0.5 align-middle transition-opacity ${
                        cursorBlink ? "opacity-100" : "opacity-0"
                      }`}
                    />
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Hint & Quick Tasks link */}
          <div className={`mt-4 flex flex-col items-center gap-2.5 transition-all duration-500 ${bootComplete ? "opacity-100" : "opacity-0"}`}>
            <div className="flex items-center justify-center gap-3">
              <div className="h-px w-8 bg-gradient-to-r from-transparent to-gray-700" />
              <span className="text-muted-foreground text-xs font-mono tracking-wider uppercase">
                PRESS ENTER TO EXECUTE
              </span>
              <div className="h-px w-8 bg-gradient-to-l from-transparent to-gray-700" />
            </div>
            <button
              type="button"
              onClick={() => navigate("/audit-tasks")}
              className="inline-flex items-center gap-1.5 text-xs font-mono text-muted-foreground hover:text-primary transition-colors"
            >
              <ClipboardList className="w-3.5 h-3.5" />
              <span>VIEW AUDIT TASKS</span>
            </button>
          </div>
        </div>
      </div>

      {/* Bottom HUD footer */}
      <div className="relative z-30 flex items-center justify-between px-6 pb-3 text-[11px] font-mono text-muted-foreground/60 pointer-events-none select-none">
        <span>DEEPAUDIT_AGENT_v{version}</span>
        <span>6-PHASE // HARDGATE</span>
      </div>

      {/* Cyberpunk Animation Styles */}
      <style>{`
        @keyframes fadeSlideIn {
          from { opacity: 0; transform: translateX(-12px); }
          to { opacity: 1; transform: translateX(0); }
        }

        .cyber-grid {
          background-image:
            linear-gradient(rgba(255,107,44,0.15) 1px, transparent 1px),
            linear-gradient(90deg, rgba(255,107,44,0.15) 1px, transparent 1px);
          background-size: 50px 50px;
          animation: gridMove 20s linear infinite;
        }

        .dark .cyber-grid {
          background-image:
            linear-gradient(rgba(255,107,44,0.1) 1px, transparent 1px),
            linear-gradient(90deg, rgba(255,107,44,0.1) 1px, transparent 1px);
        }

        @keyframes gridMove {
          0% { background-position: 0 0; }
          100% { background-position: 50px 50px; }
        }

        .scan-line {
          position: absolute;
          width: 100%;
          height: 2px;
          background: linear-gradient(90deg, transparent, rgba(255,107,44,0.5), rgba(0,255,255,0.3), transparent);
          box-shadow: 0 0 10px rgba(255,107,44,0.5), 0 0 20px rgba(0,255,255,0.3);
          animation: scanLine 4s linear infinite;
        }

        @keyframes scanLine {
          0% { top: -2px; opacity: 0; }
          10% { opacity: 1; }
          90% { opacity: 1; }
          100% { top: 100%; opacity: 0; }
        }

        .crt-effect {
          background: repeating-linear-gradient(
            0deg,
            rgba(0, 0, 0, 0.15),
            rgba(0, 0, 0, 0.15) 1px,
            transparent 1px,
            transparent 2px
          );
        }

        .glitch-overlay {
          animation: glitchOverlay 8s infinite;
        }

        @keyframes glitchOverlay {
          0%, 95%, 100% { opacity: 0; }
          96% { opacity: 0.1; background: rgba(255,0,0,0.1); transform: translateX(-2px); }
          97% { opacity: 0; }
          98% { opacity: 0.1; background: rgba(0,255,255,0.1); transform: translateX(2px); }
          99% { opacity: 0; }
        }

        .data-stream {
          width: 100%;
          height: 200%;
          background: linear-gradient(
            180deg,
            transparent 0%,
            rgba(0,255,255,0.3) 10%,
            rgba(255,107,44,0.5) 50%,
            rgba(0,255,255,0.3) 90%,
            transparent 100%
          );
          animation: dataStream 3s linear infinite;
        }

        @keyframes dataStream {
          0% { transform: translateY(-50%); }
          100% { transform: translateY(0%); }
        }

        .hex-float {
          position: absolute;
          animation: hexFloat 15s linear infinite;
        }

        @keyframes hexFloat {
          0% { top: 100%; opacity: 0; }
          10% { opacity: 0.3; }
          90% { opacity: 0.3; }
          100% { top: -10%; opacity: 0; }
        }

        .logo-glitch .glitch-layer {
          opacity: 0;
          pointer-events: none;
        }

        .dark .logo-glitch:hover .glitch-layer-1 {
          animation: glitch1 0.3s infinite;
        }

        .dark .logo-glitch:hover .glitch-layer-2 {
          animation: glitch2 0.3s infinite;
        }

        @keyframes glitch1 {
          0%, 100% { opacity: 0; transform: translate(0); }
          20% { opacity: 0.8; transform: translate(-2px, 2px); }
          40% { opacity: 0; transform: translate(0); }
          60% { opacity: 0.8; transform: translate(2px, -1px); }
          80% { opacity: 0; transform: translate(0); }
        }

        @keyframes glitch2 {
          0%, 100% { opacity: 0; transform: translate(0); }
          25% { opacity: 0.6; transform: translate(2px, -2px); }
          50% { opacity: 0; transform: translate(0); }
          75% { opacity: 0.6; transform: translate(-2px, 1px); }
        }

        .dark .logo-text {
          text-shadow:
            0 0 10px rgba(255,107,44,0.8),
            0 0 20px rgba(255,107,44,0.6),
            0 0 40px rgba(255,107,44,0.4),
            0 0 80px rgba(255,107,44,0.2);
        }

        .logo-text {
          text-shadow: 0 2px 10px rgba(255,107,44,0.2);
        }

        .dark .cyber-text {
          text-shadow: 0 0 10px rgba(0,255,255,0.5);
        }
      `}</style>
    </div>
  );
}

export default SplashScreen;
