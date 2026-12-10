"use client";

import { AlertTriangle, Check, Circle, Loader2, Radio, X } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { Connection } from "@/features/runs/hooks";
import { RunStatusBadge } from "@/features/runs/run-controls";
import {
  RUN_STEPS,
  SOURCE_STATUS_LABELS,
  STEP_LABELS,
  STOP_REASONS,
  runError,
  type RunStep,
} from "@/features/runs/labels";
import { cn, formatDateTime } from "@/lib/utils";
import type { Run } from "@/types/api";

export type StepState = "done" | "current" | "failed" | "cancelled" | "pending";

/** The step a cancelled run stopped in: the first one it hadn't finished (none if it was
 * cancelled before it started). */
function stoppedStep(run: Run): RunStep | undefined {
  if (!run.started_at) return undefined;
  return RUN_STEPS.find((s) => !run.completed_steps.includes(s));
}

export function stepState(run: Run, step: RunStep): StepState {
  if (run.completed_steps.includes(step)) return "done";
  if (run.status === "failed" && run.current_step === step) return "failed";
  if (run.status === "cancelled" && stoppedStep(run) === step) return "cancelled";
  if (run.status === "running" && run.current_step === step) return "current";
  return "pending";
}

const CONNECTION: Record<Connection, { label: string; tone: "success" | "warning" | "neutral" | "info" }> = {
  connecting: { label: "Connecting…", tone: "neutral" },
  live: { label: "Live", tone: "success" },
  reconnecting: { label: "Reconnecting…", tone: "warning" },
  polling: { label: "Updating every few seconds", tone: "info" },
  closed: { label: "Finished", tone: "neutral" },
};

function StepIcon({ state }: { state: StepState }) {
  const cls = "size-4 shrink-0";
  if (state === "done") return <Check className={cn(cls, "text-success")} aria-hidden />;
  if (state === "current") return <Loader2 className={cn(cls, "animate-spin text-info")} aria-hidden />;
  if (state === "failed") return <X className={cn(cls, "text-destructive")} aria-hidden />;
  if (state === "cancelled") return <X className={cn(cls, "text-muted-foreground")} aria-hidden />;
  return <Circle className={cn(cls, "text-muted-foreground/50")} aria-hidden />;
}

export function elapsed(run: Run, now: Date): string | null {
  if (!run.started_at) return null;
  const end = run.finished_at ? new Date(run.finished_at) : now;
  const seconds = Math.max(0, Math.round((end.getTime() - new Date(run.started_at).getTime()) / 1000));
  const m = Math.floor(seconds / 60);
  return m ? `${m} min ${seconds % 60} s` : `${seconds} s`;
}

export function RunProgress({ run, connection }: { run: Run; connection: Connection }) {
  const conn = CONNECTION[connection];
  const current = run.current_step && RUN_STEPS.includes(run.current_step as RunStep)
    ? STEP_LABELS[run.current_step as RunStep].title
    : null;
  const announce =
    run.status === "running" && current ? `Running: ${current}` : `Run ${run.status}`;
  const sourceCounts = Object.entries(run.sources).filter(([, n]) => n > 0);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <RunStatusBadge status={run.status} />
        <Badge tone={conn.tone}>
          <Radio className="size-3" aria-hidden /> {conn.label}
        </Badge>
      </div>
      <p className="sr-only" aria-live="polite">
        {announce}
      </p>

      <ol className="space-y-2" aria-label="Run steps">
        {RUN_STEPS.map((step) => {
          const state = stepState(run, step);
          return (
            <li
              key={step}
              data-state={state}
              className={cn(
                "flex items-start gap-3 rounded-md border px-3 py-2",
                state === "current" && "border-info/40 bg-info/5",
                state === "failed" && "border-destructive/40 bg-destructive/5",
              )}
            >
              <StepIcon state={state} />
              <div className="min-w-0">
                <p className={cn("text-sm font-medium", state === "pending" && "text-muted-foreground")}>
                  {STEP_LABELS[step].title}
                  <span className="sr-only"> ({state})</span>
                </p>
                <p className="text-[13px] text-muted-foreground">{STEP_LABELS[step].hint}</p>
              </div>
            </li>
          );
        })}
      </ol>

      {run.stop_reason ? (
        <p className="flex gap-2 rounded-md bg-warning/10 p-2 text-[13px] text-warning">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {STOP_REASONS[run.stop_reason] ?? run.stop_reason}
        </p>
      ) : null}
      {run.status === "cancelled" ? (
        <p className="flex gap-2 rounded-md bg-muted p-2 text-[13px] text-muted-foreground">
          <X className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {run.started_at
            ? "Cancelled by you. Pages read before that are kept; no report was written."
            : "Cancelled by you before it started."}
        </p>
      ) : null}
      {run.status === "failed" || (run.error_code && run.status !== "cancelled") ? (
        <div role="alert" className="space-y-1 rounded-md bg-destructive/10 p-2 text-[13px] text-destructive">
          <p className="font-medium">{run.error_code}</p>
          <p>{runError(run.error_code)}</p>
          {run.status !== "failed" ? <p>The run will try again.</p> : null}
        </div>
      ) : null}

      <dl className="grid grid-cols-2 gap-3 text-sm">
        <div>
          <dt className="text-xs text-muted-foreground">Attempt</dt>
          <dd>
            {run.attempt} of {run.max_attempts}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Trigger</dt>
          <dd>{run.trigger === "schedule" ? "Schedule" : "Manual"}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Started</dt>
          <dd>{run.started_at ? formatDateTime(run.started_at) : "Not yet"}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Elapsed</dt>
          <dd>{elapsed(run, new Date()) ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Sources</dt>
          <dd>
            {sourceCounts.length
              ? sourceCounts.map(([s, n]) => `${n} ${(SOURCE_STATUS_LABELS[s] ?? s).toLowerCase()}`).join(", ")
              : "None yet"}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Claims</dt>
          <dd>
            {run.claims.supported} verified, {run.claims.unsupported} unsupported
            {run.claims.extraction_failed ? `, ${run.claims.extraction_failed} pages failed` : ""}
          </dd>
        </div>
      </dl>
    </div>
  );
}
