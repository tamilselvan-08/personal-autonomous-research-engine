"use client";

import { CalendarClock, Pause, Play } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/misc";
import {
  isTerminal,
  useClearSchedule,
  useRuns,
  useSetSchedule,
  useStartRun,
  useToggleSchedulePause,
} from "@/features/runs/hooks";
import { RUN_STATUS_LABELS, runError } from "@/features/runs/labels";
import { SchedulePicker } from "@/features/runs/schedule-picker";
import {
  choiceFromSchedule,
  describeInterval,
  describeRuns,
  scheduleFromChoice,
  type ScheduleChoice,
  type ScheduleErrors,
} from "@/features/runs/schedule-presets";
import { ApiError, errorMessage } from "@/lib/api-client";
import { formatDateTime } from "@/lib/utils";
import type { ResearchTask, RunSummary, TaskStatus } from "@/types/api";

const RUNNABLE: ReadonlySet<TaskStatus> = new Set(["approved", "completed", "failed", "cancelled"]);
const ACTIVE: ReadonlySet<TaskStatus> = new Set(["queued", "running", "paused"]);

export function RunStatusBadge({ status }: { status: string }) {
  const meta = RUN_STATUS_LABELS[status] ?? {
    label: status,
    tone: "neutral" as const,
  };
  return <Badge tone={meta.tone}>{meta.label}</Badge>;
}

export function runHref(taskId: string, runId: string): string {
  return `/research/${taskId}/runs/${runId}`;
}

function runNowHint(status: TaskStatus): string | null {
  if (ACTIVE.has(status)) return "A run is already in progress.";
  if (!RUNNABLE.has(status)) return "Approve a research plan before running this task.";
  return null;
}

/** API errors in words, with the eligibility reasons the API gives. */
function StartError({ error, latest }: { error: unknown; latest?: RunSummary }) {
  if (!(error instanceof ApiError))
    return <p className="text-sm text-destructive">{errorMessage(error)}</p>;
  const reasons = Array.isArray(error.details.reasons)
    ? (error.details.reasons as { code: string; message: string }[])
    : [];
  return (
    <div role="alert" className="space-y-1 text-sm text-destructive">
      <p>{error.code === "TASK_NOT_ELIGIBLE" ? "This task can't run yet:" : error.message}</p>
      {reasons.length ? (
        <ul className="list-disc pl-5">
          {reasons.map((r) => (
            <li key={r.code}>{r.message}</li>
          ))}
        </ul>
      ) : null}
      {error.code === "RUN_ALREADY_ACTIVE" && latest ? (
        <Link className="underline" href={runHref(latest.task_id, latest.id)}>
          Open the active run
        </Link>
      ) : null}
    </div>
  );
}

function RecentRuns({ runs }: { runs: RunSummary[] }) {
  if (!runs.length) return <p className="text-sm text-muted-foreground">No runs yet.</p>;
  return (
    <ul className="divide-y rounded-md border" aria-label="Recent runs">
      {runs.map((run) => (
        <li key={run.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-sm">
          <RunStatusBadge status={run.status} />
          <span className="text-muted-foreground">
            {run.trigger === "schedule" ? "Scheduled" : "Manual"}
          </span>
          <span className="text-muted-foreground">
            {formatDateTime(run.started_at ?? run.created_at)}
          </span>
          {run.error_code ? (
            <span className="text-destructive" title={runError(run.error_code) ?? undefined}>
              {run.error_code}
            </span>
          ) : null}
          {run.report_id ? <Badge tone="success">Report</Badge> : null}
          <Link
            href={runHref(run.task_id, run.id)}
            className="ml-auto text-primary hover:underline"
          >
            {isTerminal(run.status) ? "View" : "Watch live"}
          </Link>
        </li>
      ))}
    </ul>
  );
}

function ScheduleForm({ task, onDone }: { task: ResearchTask; onDone: () => void }) {
  const setSchedule = useSetSchedule(task.id);
  const [choice, setChoice] = useState<ScheduleChoice>(() =>
    choiceFromSchedule(task.schedule_interval_minutes, task.max_runs),
  );
  const [errors, setErrors] = useState<ScheduleErrors>({});
  const serverErrors: ScheduleErrors =
    setSchedule.error instanceof ApiError ? setSchedule.error.fieldMessages() : {};
  const shown = { ...serverErrors, ...errors };

  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        const { value, errors: found } = scheduleFromChoice(choice);
        setErrors(found);
        if (!value) return;
        setSchedule.mutate(value, {
          onSuccess: () => {
            toast.success("Schedule saved");
            onDone();
          },
        });
      }}
    >
      <SchedulePicker value={choice} onChange={setChoice} errors={shown} idPrefix="task-schedule" />
      {setSchedule.isError && !Object.keys(serverErrors).length ? (
        <StartError error={setSchedule.error} />
      ) : null}
      <div className="flex gap-2">
        <Button type="submit" disabled={setSchedule.isPending}>
          {setSchedule.isPending ? "Saving…" : "Save schedule"}
        </Button>
        {task.schedule_interval_minutes ? (
          <Button type="button" variant="outline" onClick={onDone}>
            Cancel
          </Button>
        ) : null}
      </div>
    </form>
  );
}

function ScheduleSection({ task }: { task: ResearchTask }) {
  const [editing, setEditing] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const clear = useClearSchedule(task.id);
  const toggle = useToggleSchedulePause(task.id);
  const scheduled = task.schedule_interval_minutes != null && task.next_run_at != null;
  const paused = scheduled && task.schedule_paused_at != null;

  return (
    <section aria-labelledby="schedule-heading" className="space-y-3">
      <h3 id="schedule-heading" className="flex items-center gap-2 text-sm font-semibold">
        <CalendarClock className="size-4" aria-hidden /> Schedule
      </h3>
      {scheduled && !editing ? (
        <div className="flex flex-wrap items-center gap-3 rounded-md border p-3 text-sm">
          {paused ? <Badge tone="warning">Paused</Badge> : null}
          <p>
            {paused ? (
              <>
                Paused · runs {describeInterval(task.schedule_interval_minutes!).toLowerCase()} when resumed
              </>
            ) : (
              <>
                {describeInterval(task.schedule_interval_minutes!)} · next run{" "}
                <time dateTime={task.next_run_at!}>{formatDateTime(task.next_run_at!)}</time>
              </>
            )}
            {task.max_runs ? (
              <>
                {" "}
                · {task.runs_completed ?? 0} of {task.max_runs} runs
              </>
            ) : (
              <> · {describeRuns(null)}</>
            )}
          </p>
          <div className="ml-auto flex gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={toggle.isPending}
              aria-pressed={paused}
              onClick={() =>
                toggle.mutate(!paused, {
                  onSuccess: () => toast.success(paused ? "Schedule resumed" : "Schedule paused"),
                  onError: (error) => toast.error(errorMessage(error)),
                })
              }
            >
              {paused ? <Play /> : <Pause />} {paused ? "Resume" : "Pause"}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
              Change
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="text-destructive hover:text-destructive"
              onClick={() => setConfirmStop(true)}
            >
              Stop schedule
            </Button>
          </div>
        </div>
      ) : RUNNABLE.has(task.status) || ACTIVE.has(task.status) || editing ? (
        <ScheduleForm task={task} onDone={() => setEditing(false)} />
      ) : (
        <p className="text-sm text-muted-foreground">
          Approve a research plan to run this task on a schedule.
        </p>
      )}
      <ConfirmDialog
        open={confirmStop}
        onOpenChange={(open) => {
          if (!open) clear.reset();
          setConfirmStop(open);
        }}
        title="Stop the schedule?"
        description="No more runs will start on their own. Runs already queued or running continue."
        confirmLabel="Stop schedule"
        pendingLabel="Stopping…"
        destructive
        pending={clear.isPending}
        error={clear.isError ? errorMessage(clear.error) : null}
        onConfirm={() =>
          clear.mutate(undefined, {
            onSuccess: () => {
              toast.success("Schedule stopped");
              setConfirmStop(false);
            },
          })
        }
      />
    </section>
  );
}

/** "Runs" card on the task page: Run now, recent runs and the recurring schedule. */
export function RunControls({ task }: { task: ResearchTask }) {
  const router = useRouter();
  const runs = useRuns(task.id);
  const start = useStartRun(task.id);
  const hint = runNowHint(task.status);
  const latest = runs.data?.items[0];

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle>Runs</CardTitle>
          <CardDescription>Run the approved plan now, or on a schedule.</CardDescription>
        </div>
        <Button
          disabled={!!hint || start.isPending}
          title={hint ?? undefined}
          onClick={() =>
            start.mutate(undefined, {
              onSuccess: (run) => router.push(runHref(task.id, run.id)),
            })
          }
        >
          <Play /> {start.isPending ? "Starting…" : "Run now"}
        </Button>
      </CardHeader>
      <CardContent className="space-y-5">
        {hint ? <p className="text-[13px] text-muted-foreground">{hint}</p> : null}
        {start.isError ? <StartError error={start.error} latest={latest} /> : null}
        {runs.isPending ? (
          <Skeleton className="h-16 w-full" />
        ) : runs.isError ? (
          <p className="text-sm text-destructive">{errorMessage(runs.error)}</p>
        ) : (
          <RecentRuns runs={runs.data.items} />
        )}
        <ScheduleSection task={task} />
      </CardContent>
    </Card>
  );
}
