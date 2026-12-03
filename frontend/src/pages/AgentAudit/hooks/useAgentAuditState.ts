import i18n from "@/i18n";
import { isAxiosError } from "axios";
import { SessionExpiredError } from "@/shared/api/serverClient";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import {
  getAgentBlackboard, getAgentEvents, getAgentFindings, getAgentSignals, getAgentSlices,
  getAgentTask, getAgentTree, listAgentEvents, streamAgentEvents,
} from "@/shared/api/agentTasks";
import { buildAgentTree, isTaskRunning } from "../utils";
import { emptyTrace, prependTrace, reduceTrace, type TraceEvent } from "../trace";
import { isV2Task } from "../workbench";

export interface AuditResource<T> {
  data: T | null;
  error: string | null;
  refresh: () => void;
}

// Each endpoint can fail and retry independently. Coalesce invalidations that arrive during a read.
function useResource<T>(load: (signal: AbortSignal) => Promise<T>, enabled: boolean): AuditResource<T> {
  const [result, setResult] = useState<{ data: T | null; error: string | null }>({ data: null, error: null });
  const reader = useRef<() => void>(() => {});
  const refresh = useCallback(() => reader.current(), []);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let busy = false;
    let queued = false;
    async function read() {
      if (busy) { queued = true; return; }
      busy = true;
      do {
        queued = false;
        try {
          const data = await load(controller.signal);
          if (!controller.signal.aborted) setResult({ data, error: null });
        } catch (error) {
          if (!controller.signal.aborted) setResult(last => ({ ...last, error: error instanceof Error ? error.message : i18n.t("agent:requestFailed") }));
        }
      } while (!controller.signal.aborted && queued);
      busy = false;
    }
    reader.current = read;
    void read();
    return () => { controller.abort(); reader.current = () => {}; };
  }, [load, enabled]);
  return { ...result, refresh };
}

async function readPages<T extends { id: string }>(fetchPage: (skip: number, limit: number) => Promise<T[]>, signal: AbortSignal) {
  const limit = 200;
  const found = new Map<string, T>();
  for (let skip = 0; ; skip += limit) {
    signal.throwIfAborted();
    const page = await fetchPage(skip, limit);
    const previousSize = found.size;
    for (const record of page) found.set(record.id, record);
    if (page.length !== limit || previousSize === found.size) return Array.from(found.values());
  }
}

type TraceMode = "loading" | "live" | "history";
export type TraceConnection = "loading" | "connecting" | "live" | "history" | "retrying" | "error";
const terminalEvents = new Set(["task_complete", "task_cancel", "task_error", "task_end"]);
const liveDeltas = new Set(["reasoning_delta", "thinking_delta"]);
const EVENT_PAGE_SIZE = 500;

function createTraceJournal() {
  let state = emptyTrace();
  let readingEarlier = false;
  const listeners = new Set<() => void>();
  const notify = () => listeners.forEach(listener => listener());
  return {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    append(events: TraceEvent[]) {
      state = reduceTrace(state, events, readingEarlier);
      notify();
    },
    async prepend(read: () => Promise<TraceEvent[]>) {
      // Keep the requested boundary in place while newer live or replay events arrive.
      readingEarlier = true;
      try {
        const page = await read();
        state = prependTrace(state, page);
        return page;
      } finally {
        readingEarlier = false;
        state = reduceTrace(state, []);
        notify();
      }
    },
  };
}

function useTrace(taskId: string, mode: TraceMode, onChanges: (types: Set<string>) => void) {
  const [journal] = useState(createTraceJournal);
  const [connection, setConnection] = useState<TraceConnection>("loading");
  const [error, setError] = useState<string | null>(null);
  const [attempt, retry] = useReducer((value: number) => value + 1, 0);
  const cursor = useRef(0);
  const earlierRequest = useRef<AbortController | null>(null);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const [earlierError, setEarlierError] = useState<string | null>(null);
  const [historyStart, setHistoryStart] = useState<number | null>(null);
  useEffect(() => () => earlierRequest.current?.abort(), [taskId]);

  function earlierCursor() {
    const { earliestSequence, trimmed } = journal.getSnapshot();
    return earliestSequence != null && earliestSequence > (historyStart ?? 0) && (trimmed > 0 || earliestSequence > 1)
      ? earliestSequence : null;
  }

  async function loadEarlier() {
    const before = earlierCursor();
    if (earlierRequest.current || before == null) return false;
    const controller = new AbortController();
    earlierRequest.current = controller;
    setLoadingEarlier(true);
    setEarlierError(null);
    try {
      const page = await journal.prepend(() => listAgentEvents(taskId, { before_sequence: before, limit: EVENT_PAGE_SIZE }, controller.signal));
      if (controller.signal.aborted) return false;
      if (page.length < EVENT_PAGE_SIZE) setHistoryStart(page[0]?.sequence ?? before);
      return page.length > 0;
    } catch {
      if (!controller.signal.aborted) setEarlierError(i18n.t("agent:couldNotLoadEarlierLogs"));
      return false;
    } finally {
      earlierRequest.current = null;
      if (!controller.signal.aborted) setLoadingEarlier(false);
    }
  }

  useEffect(() => {
    if (mode === "loading") return;
    const controller = new AbortController();
    let reconnect: ReturnType<typeof setTimeout>;
    let renderTimer: ReturnType<typeof setTimeout> | undefined;
    let changeTimer: ReturnType<typeof setTimeout> | undefined;
    let events: TraceEvent[] = [];
    let received = cursor.current;
    const changes = new Set<string>();
    let delay = 1000;

    const append = (page: TraceEvent[], source: "history" | "live") => {
      if (!page.length) return;
      // Live tokens can disappear on a process crash. Every row read from REST is durable.
      journal.append(page.map(event => {
        if (source === "live" && liveDeltas.has(event.event_type || event.type || "")) return { ...event, sequence: undefined };
        cursor.current = Math.max(cursor.current, event.sequence ?? 0);
        return event;
      }));
    };
    const flush = () => { append(events, "live"); events = []; renderTimer = undefined; };
    const invalidate = () => { onChanges(changes); changes.clear(); changeTimer = undefined; };

    async function replay(collectChanges: boolean) {
      while (!controller.signal.aborted) {
        const after = cursor.current;
        const page = await getAgentEvents(taskId, { after_sequence: after, limit: EVENT_PAGE_SIZE });
        if (controller.signal.aborted) return;
        append(page, "history");
        if (collectChanges) for (const event of page) changes.add(event.event_type);
        if (page.length < EVENT_PAGE_SIZE) return;
        if (cursor.current <= after) throw new Error(i18n.t("agent:theExecutionTraceCursorDidNotAdvance"));
      }
    }

    async function connect() {
      try {
        setConnection("loading");
        setError(null);
        // Replay before connecting, including upon reconnect. A closed task only needs the journal.
        await replay(mode === "live");
        if (controller.signal.aborted) return;
        received = cursor.current;
        if (changes.size) invalidate();
        if (mode === "history") { setConnection("history"); return; }
        setConnection("connecting");
        const stream = streamAgentEvents(taskId, cursor.current, controller.signal, () => {
          if (!controller.signal.aborted) setConnection("live");
        });
        for await (const event of stream) {
          if (controller.signal.aborted) return;
          delay = 1000;
          const type = event.event_type || event.type || "";
          if (type === "timeout") break;
          if (type === "heartbeat" && !event.sequence) continue;
          if (event.sequence && event.sequence > received + 1) {
            clearTimeout(renderTimer);
            flush();
            await replay(true);
            if (controller.signal.aborted) return;
            received = Math.max(received, cursor.current);
            changeTimer ??= setTimeout(invalidate, 350);
          }
          // Backfill may have delivered the durable result of this very delta.
          // The synthetic task_end can share the final durable sequence and still signals EOF.
          const endAtCursor = type === "task_end" && event.sequence === received;
          if (event.sequence && event.sequence <= received && !endAtCursor) continue;
          received = Math.max(received, event.sequence ?? 0);
          events.push(event);
          if (events.length >= 500) {
            clearTimeout(renderTimer);
            flush();
          } else {
            renderTimer ??= setTimeout(flush, 48);
          }
          if (!["reasoning_delta", "thinking_delta", "thinking_token", "heartbeat"].includes(type)) {
            changes.add(type);
            changeTimer ??= setTimeout(invalidate, 350);
          }
          if (terminalEvents.has(type)) {
            clearTimeout(renderTimer);
            clearTimeout(changeTimer);
            flush();
            invalidate();
            setConnection("history");
            return;
          }
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : i18n.t("agent:couldNotLoadExecutionTrace"));
        if (err instanceof SessionExpiredError || (isAxiosError(err) && err.response?.status === 401)) {
          setConnection("error");
          return;
        }
      }
      if (controller.signal.aborted) return;
      clearTimeout(renderTimer);
      flush();
      if (mode === "history") { setConnection("error"); return; }
      setConnection("retrying");
      reconnect = setTimeout(connect, delay);
      delay = Math.min(15000, delay * 2);
    }
    void connect();
    return () => {
      controller.abort();
      clearTimeout(reconnect);
      clearTimeout(renderTimer);
      clearTimeout(changeTimer);
      flush();
    };
  }, [taskId, mode, attempt, onChanges, journal]);
  return {
    journal, get rows() { return journal.getSnapshot().rows; }, connection, error, retry,
    get hasEarlierHistory() { return earlierCursor() != null; }, loadingEarlier, earlierError, loadEarlier,
  };
}

export function useAgentAuditState(taskId: string) {
  const task = useResource(useCallback(() => getAgentTask(taskId), [taskId]), true);
  const ready = !!task.data;
  const v2 = !!task.data && isV2Task(task.data);
  const running = v2 && isTaskRunning(task.data?.status);
  const findings = useResource(useCallback((signal: AbortSignal) => readPages(
    (skip, limit) => getAgentFindings(taskId, { ...(v2 && { include_rejected: true }), skip, limit }), signal,
  ), [taskId, v2]), ready);
  const tree = useResource(useCallback(() => getAgentTree(taskId, !v2), [taskId, v2]), ready);
  const slices = useResource(useCallback(() => getAgentSlices(taskId), [taskId]), v2);
  const signals = useResource(useCallback((signal: AbortSignal) => readPages(
    (skip, limit) => getAgentSignals(taskId, { skip, limit }), signal,
  ), [taskId]), v2);
  const blackboard = useResource(useCallback(() => getAgentBlackboard(taskId), [taskId]), v2);
  const treeNodes = useMemo(() => buildAgentTree(tree.data?.nodes ?? []), [tree.data]);
  const refreshTask = task.refresh, refreshTree = tree.refresh, refreshFindings = findings.refresh;
  const refreshSlices = slices.refresh, refreshSignals = signals.refresh, refreshNotes = blackboard.refresh;

  const onChanges = useCallback((types: Set<string>) => {
    // Slice and review checkpoints also update their materialized workbench data.
    const snapshot = types.has("phase_start") || [...types].some(type => terminalEvents.has(type));
    const finding = [...types].some(type => type.startsWith("finding"));
    if (snapshot || finding) refreshFindings();
    const slicesChanged = types.has("slice_update") || types.has("slice_complete");
    if (snapshot || slicesChanged || finding) refreshSlices();
    if (snapshot || types.has("signal_update") || slicesChanged || finding) refreshSignals();
    if (snapshot || types.has("note_recorded")) refreshNotes();
    if (snapshot || finding || slicesChanged) refreshTask();
    if (snapshot || [...types].some(type => /^(agent_|node_|dispatch)/.test(type))) refreshTree();
  }, [refreshTask, refreshTree, refreshFindings, refreshSlices, refreshSignals, refreshNotes]);

  const trace = useTrace(taskId, !ready ? "loading" : running ? "live" : "history", onChanges);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => { refreshTask(); refreshTree(); }, 5000);
    return () => clearInterval(timer);
  }, [running, refreshTask, refreshTree]);

  // A final REST read also covers tasks that finish while the stream is disconnected.
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && !running) onChanges(new Set(["task_end"]));
    wasRunning.current = running;
  }, [running, onChanges]);

  return { task, findings, tree, treeNodes, slices, signals, blackboard, trace, v2, running };
}

export type AgentAuditStateHook = ReturnType<typeof useAgentAuditState>;
