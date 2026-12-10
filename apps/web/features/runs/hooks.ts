"use client";

import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { TERMINAL_RUN_STATUSES } from "@/features/runs/labels";
import { api, queryKeys } from "@/lib/api";
import { ApiError } from "@/lib/api-client";
import type { ClaimFilter, ReportMessage, Run, ScheduleInput } from "@/types/api";

const PAGE_SIZE = 50;
/** After this many stream errors in a row, stop reconnecting and poll instead. */
export const MAX_STREAM_ERRORS = 3;
export const POLL_MS = 5000;

export const isTerminal = (status: string | undefined) =>
  status !== undefined && TERMINAL_RUN_STATUSES.has(status);

// --- queries ------------------------------------------------------------------------------------

/** Recent runs of a task; polls while the newest one is queued or running. */
export function useRuns(taskId: string) {
  return useQuery({
    queryKey: queryKeys.runs(taskId),
    queryFn: () => api.runs.list(taskId),
    refetchInterval: (query) => {
      const latest = query.state.data?.items[0];
      return latest && !isTerminal(latest.status) ? POLL_MS : false;
    },
  });
}

/** One run. `poll` is set when the live stream is unavailable. */
export function useRun(runId: string, poll = false) {
  return useQuery({
    queryKey: queryKeys.run(runId),
    queryFn: () => api.runs.get(runId),
    refetchInterval: (query) => (poll && !isTerminal(query.state.data?.status) ? POLL_MS : false),
  });
}

export function useRunSources(runId: string) {
  return useInfiniteQuery({
    queryKey: queryKeys.runSources(runId),
    queryFn: ({ pageParam }) => api.runs.sources(runId, pageParam, PAGE_SIZE),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page < last.pages ? last.page + 1 : undefined),
  });
}

export function useRunClaims(runId: string, filter: ClaimFilter) {
  return useInfiniteQuery({
    queryKey: queryKeys.runClaims(runId, filter),
    queryFn: ({ pageParam }) => api.runs.claims(runId, filter, pageParam, PAGE_SIZE),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page < last.pages ? last.page + 1 : undefined),
  });
}

/** The verified report; only fetched once the run says it has one. */
export function useRunReport(runId: string, reportId: string | null | undefined) {
  return useQuery({
    queryKey: queryKeys.runReport(runId),
    queryFn: () => api.runs.report(runId),
    enabled: !!reportId,
    retry: false,
  });
}

/** The report's follow-up thread (only for a completed run with a report). */
export function useReportMessages(runId: string, enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.runMessages(runId),
    queryFn: () => api.runs.messages(runId),
    enabled,
  });
}

// --- mutations ----------------------------------------------------------------------------------

export function invalidateTask(qc: QueryClient, taskId: string) {
  void qc.invalidateQueries({ queryKey: queryKeys.task(taskId) });
  void qc.invalidateQueries({ queryKey: queryKeys.runs(taskId) });
  void qc.invalidateQueries({ queryKey: queryKeys.taskList({}).slice(0, 2) });
  void qc.invalidateQueries({ queryKey: queryKeys.taskStats });
}

export function useStartRun(taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.runs.start(taskId),
    onSuccess: (run) => qc.setQueryData(queryKeys.run(run.id), run),
    onSettled: () => invalidateTask(qc, taskId),
  });
}

/** Cancel a queued or running run. The returned snapshot replaces the cached run; the live
 * stream then delivers the same `cancelled` status and closes. */
export function useCancelRun(runId: string, taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.runs.cancel(runId),
    onSuccess: (run) => qc.setQueryData(queryKeys.run(run.id), run),
    onSettled: () => invalidateTask(qc, taskId),
  });
}

export function useSetSchedule(taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: ScheduleInput) => api.runs.setSchedule(taskId, input),
    onSuccess: (task) => qc.setQueryData(queryKeys.task(taskId), task),
    onSettled: () => invalidateTask(qc, taskId),
  });
}

/** Pause or resume a task's schedule; the interval and run limit are kept. */
export function useToggleSchedulePause(taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (pause: boolean) =>
      pause ? api.runs.pauseSchedule(taskId) : api.runs.resumeSchedule(taskId),
    onSuccess: (task) => qc.setQueryData(queryKeys.task(taskId), task),
    onSettled: () => invalidateTask(qc, taskId),
  });
}

/** What changed since the previous completed run; null when there is no earlier run. */
export function useRunChanges(runId: string, enabled: boolean) {
  return useQuery({
    queryKey: queryKeys.runChanges(runId),
    enabled,
    retry: false,
    queryFn: async () => {
      try {
        return await api.runs.changes(runId);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },
  });
}

export function useClearSchedule(taskId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.runs.clearSchedule(taskId),
    onSuccess: (task) => qc.setQueryData(queryKeys.task(taskId), task),
    onSettled: () => invalidateTask(qc, taskId),
  });
}

// --- live status (SSE) --------------------------------------------------------------------------

export type Connection = "connecting" | "live" | "reconnecting" | "polling" | "closed";

/** What changes in a snapshot that means sources, claims or the report may have changed. */
function progressKey(run: Run): string {
  return JSON.stringify([
    run.status,
    run.current_step,
    run.attempt,
    run.completed_steps,
    run.sources,
    run.claims,
    run.report_id,
  ]);
}

/**
 * Follow a run over server-sent events (`GET /runs/{id}/events`). Each snapshot is written into
 * the `run` query cache, so the page and the stream share one source of truth. The stream closes
 * on a terminal status and on unmount (freeing the server's per-user stream slot). It reconnects
 * after the server's time limit, and after repeated errors it falls back to polling.
 *
 * Mount it under `key={runId}`: state isn't reset when `runId` changes.
 */
export function useRunEvents(runId: string, enabled = true): Connection {
  const qc = useQueryClient();
  const [connection, setConnection] = useState<Connection>(
    typeof EventSource === "undefined" ? "polling" : "connecting",
  );
  const lastKey = useRef<string | null>(null);

  useEffect(() => {
    if (!enabled || typeof EventSource === "undefined") return;
    let source: EventSource | null = null;
    let errors = 0;
    let stopped = false;

    const apply = (run: Run) => {
      qc.setQueryData(queryKeys.run(runId), run);
      const key = progressKey(run);
      if (key !== lastKey.current) {
        const first = lastKey.current === null;
        lastKey.current = key;
        if (!first || isTerminal(run.status)) {
          void qc.invalidateQueries({ queryKey: queryKeys.runSources(runId) });
          void qc.invalidateQueries({ queryKey: ["runs", runId, "claims"] });
        }
        invalidateTask(qc, run.task_id);
      }
      if (isTerminal(run.status)) {
        void qc.invalidateQueries({ queryKey: queryKeys.runReport(runId) });
        stop("closed");
      }
    };

    const stop = (state: Connection) => {
      stopped = true;
      source?.close();
      source = null;
      setConnection(state);
    };

    const open = () => {
      const es = new EventSource(api.runs.eventsUrl(runId), { withCredentials: true });
      source = es;
      es.onopen = () => {
        errors = 0;
        setConnection("live");
      };
      es.addEventListener("run", (event) => {
        errors = 0;
        setConnection("live");
        try {
          apply(JSON.parse((event as MessageEvent<string>).data) as Run);
        } catch {
          // A malformed event is ignored; the next snapshot replaces it.
        }
      });
      es.addEventListener("timeout", () => {
        // The server ends long streams; open a fresh one.
        es.close();
        if (!stopped) open();
      });
      es.addEventListener("gone", () => {
        void qc.invalidateQueries({ queryKey: queryKeys.run(runId) });
        stop("closed");
      });
      es.onerror = () => {
        if (stopped) return;
        errors += 1;
        if (errors >= MAX_STREAM_ERRORS) {
          stop("polling");
        } else {
          setConnection("reconnecting"); // EventSource retries by itself
        }
      };
    };

    open();
    return () => {
      stopped = true;
      source?.close();
    };
  }, [enabled, qc, runId]);

  return connection;
}

/** Ask a follow-up question; both turns are appended to the thread on success. */
export function useAskFollowUp(runId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (question: string) => api.runs.ask(runId, question),
    onSuccess: ({ question, answer }) =>
      qc.setQueryData<ReportMessage[]>(queryKeys.runMessages(runId), (old) => [
        ...(old ?? []),
        question,
        answer,
      ]),
  });
}
