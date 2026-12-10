"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ClipboardCheck, Clock, Coins, Layers, Play, Target } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Segmented } from "@/components/ui/segmented";
import { formatRange, humanize, PlanView } from "@/features/plans/plan-view";
import { planStatusMeta } from "@/features/plans/status";
import { invalidateTask } from "@/features/runs/hooks";
import { runHref } from "@/features/runs/run-controls";
import { SchedulePicker } from "@/features/runs/schedule-picker";
import {
  DEFAULT_CHOICE,
  describeInterval,
  describeRuns,
  scheduleFromChoice,
  type ScheduleChoice,
  type ScheduleErrors,
  type ScheduleValue,
} from "@/features/runs/schedule-presets";
import { api, queryKeys } from "@/lib/api";
import { ApiError, errorMessage } from "@/lib/api-client";
import { useEnter, useStaggerIn } from "@/lib/motion";
import type { PlanStatus, ResearchPlan, ResearchTask, Run } from "@/types/api";

export type ApproveStage = "approve" | "schedule" | "start";

export class ApproveAndRunError extends Error {
  readonly stage: ApproveStage;
  override readonly cause: unknown;

  constructor(stage: ApproveStage, cause: unknown) {
    super(errorMessage(cause));
    this.stage = stage;
    this.cause = cause;
  }
}

/**
 * Approve this exact plan version, optionally set the schedule, then start a run. Each step
 * is a separate API call: if approval succeeds and a later step fails, the plan stays
 * approved and the error says so.
 */
/** Plan states the API moves to under review before it can approve them. */
const NEEDS_REVIEW_START: ReadonlySet<PlanStatus> = new Set(["generated", "changes_requested", "approval_revoked"]);

export function useApproveAndRun(task: ResearchTask, plan: ResearchPlan) {
  const qc = useQueryClient();
  return useMutation<Run, ApproveAndRunError, ScheduleValue | null>({
    mutationFn: async (schedule) => {
      let stage: ApproveStage = "approve";
      try {
        if (NEEDS_REVIEW_START.has(plan.status)) {
          // Approval needs the version under review; start it the way the review page does.
          await api.review.decide(plan.id, { action: "start_review", expected_status: plan.status });
        }
        await api.review.approve(plan.id, {
          plan_version: plan.version,
          content_hash: plan.content_hash,
          confirm: true,
        });
        if (schedule) {
          stage = "schedule";
          await api.runs.setSchedule(task.id, schedule);
        }
        stage = "start";
        return await api.runs.start(task.id);
      } catch (error) {
        throw new ApproveAndRunError(stage, error);
      }
    },
    onSuccess: (run) => qc.setQueryData(queryKeys.run(run.id), run),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["plans"] });
      void qc.invalidateQueries({ queryKey: queryKeys.plans(task.id) });
      invalidateTask(qc, task.id);
    },
  });
}

function Stat({ icon, label, children }: { icon: ReactNode; label: string; children: ReactNode }) {
  return (
    <div data-animate className="space-y-1 rounded-xl border bg-background/60 px-3 py-2.5">
      <dt className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
        {icon}
        {label}
      </dt>
      <dd className="text-sm font-semibold tabular-nums">{children}</dd>
    </div>
  );
}

function ApproveError({ error, task, plan }: { error: ApproveAndRunError; task: ResearchTask; plan: ResearchPlan }) {
  const code = error.cause instanceof ApiError ? error.cause.code : null;
  const reviewLink = (
    <Link className="font-medium underline underline-offset-2" href={`/research/${task.id}/plans/${plan.id}`}>
      Review &amp; edit the plan
    </Link>
  );
  return (
    <div role="alert" className="space-y-1 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
      {error.stage === "approve" ? (
        <p>The plan couldn&apos;t be approved: {error.message}</p>
      ) : (
        <p>
          The plan is approved, but {error.stage === "schedule" ? "the schedule couldn't be saved" : "the run couldn't start"}:{" "}
          {error.message} You can start it from Runs below.
        </p>
      )}
      {error.stage === "approve" && code !== "UNAUTHENTICATED" ? <p>{reviewLink}</p> : null}
    </div>
  );
}

/** The plan at a glance, with one primary action: Approve & Run Now. */
export function PlanSummary({
  task,
  plan,
  isLatest,
  initialSchedule,
}: {
  task: ResearchTask;
  plan: ResearchPlan;
  isLatest: boolean;
  initialSchedule: ScheduleChoice | null;
}) {
  const router = useRouter();
  const c = plan.content;
  const est = c.estimates;
  const approveRun = useApproveAndRun(task, plan);
  const [mode, setMode] = useState<"once" | "repeat">(initialSchedule ? "repeat" : "once");
  const [schedule, setSchedule] = useState<ScheduleChoice>(initialSchedule ?? DEFAULT_CHOICE);
  const [scheduleErrors, setScheduleErrors] = useState<ScheduleErrors>({});
  const [confirming, setConfirming] = useState(false);
  const [showPlan, setShowPlan] = useState(false);
  const scope = useRef<HTMLDivElement>(null);
  const planRef = useRef<HTMLDivElement>(null);
  useStaggerIn(scope, [plan.id]);
  useEnter(planRef, [showPlan]);

  const canApprove = task.status === "awaiting_approval" && isLatest;
  const planned = mode === "repeat" ? scheduleFromChoice(schedule) : null;
  const status = planStatusMeta(plan.status);
  const target = c.scope.target_entity_count ?? est.target_entities;

  function openConfirm() {
    if (planned && !planned.value) {
      setScheduleErrors(planned.errors);
      return;
    }
    setScheduleErrors({});
    approveRun.reset();
    setConfirming(true);
  }

  return (
    <div ref={scope} className="space-y-5">
      <div data-animate className="space-y-2">
        <div className="flex flex-wrap items-center gap-2 text-[12px] text-muted-foreground">
          <Badge tone={status.tone}>{status.label}</Badge>
          <span>Version {plan.version}</span>
          <span aria-hidden>·</span>
          <span>
            {plan.planner_provider} / <code>{plan.planner_model}</code>
          </span>
        </div>
        <h3 className="text-lg font-semibold tracking-tight">{plan.title}</h3>
        <p className="text-sm leading-relaxed text-muted-foreground">{c.objective_summary}</p>
      </div>

      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Stat icon={<Target className="size-3.5" aria-hidden />} label="Entities">
          {target}
        </Stat>
        <Stat icon={<Layers className="size-3.5" aria-hidden />} label="Fields">
          {c.data_fields.length}
        </Stat>
        <Stat icon={<Clock className="size-3.5" aria-hidden />} label="Est. time">
          {formatRange(est.duration_minutes)}
        </Stat>
        <Stat icon={<Coins className="size-3.5" aria-hidden />} label="Est. AI cost">
          {est.ai_cost_usd ? formatRange(est.ai_cost_usd) : "Not estimated"}
        </Stat>
      </dl>

      {c.data_fields.length ? (
        <ul data-animate className="flex flex-wrap gap-1.5" aria-label="Fields to collect">
          {c.data_fields.map((f) => (
            <li key={f.field_name} className="rounded-full border px-2.5 py-0.5 text-xs" title={f.field_description}>
              {humanize(f.field_name)}
              {f.required ? <span className="sr-only"> (required)</span> : null}
            </li>
          ))}
        </ul>
      ) : null}

      {canApprove ? (
        <div data-animate className="space-y-4 rounded-2xl border bg-background/60 p-4">
          <Segmented<"once" | "repeat">
            label="How to run"
            size="sm"
            value={mode}
            onChange={setMode}
            options={[
              { value: "once", label: "Run once" },
              { value: "repeat", label: "Repeat on a schedule" },
            ]}
          />
          {mode === "repeat" ? (
            <SchedulePicker value={schedule} onChange={setSchedule} errors={scheduleErrors} idPrefix="plan-schedule" />
          ) : null}
          <div className="flex flex-wrap items-center gap-2">
            <Button size="lg" className="rounded-full" onClick={openConfirm} disabled={approveRun.isPending}>
              <Play /> {mode === "repeat" ? "Approve, run now & repeat" : "Approve & Run Now"}
            </Button>
            <Button variant="outline" size="lg" className="rounded-full" asChild>
              <Link href={`/research/${task.id}/plans/${plan.id}`}>
                <ClipboardCheck /> Review &amp; edit
              </Link>
            </Button>
          </div>
          {approveRun.error ? <ApproveError error={approveRun.error} task={task} plan={plan} /> : null}
        </div>
      ) : (
        <div data-animate className="flex flex-wrap items-center gap-2">
          <Button variant="outline" className="rounded-full" asChild>
            <Link href={`/research/${task.id}/plans/${plan.id}`}>
              <ClipboardCheck /> Open review page
            </Link>
          </Button>
          {!isLatest ? (
            <p className="text-[13px] text-muted-foreground">A newer version exists; only the newest can be approved.</p>
          ) : null}
        </div>
      )}

      <div className="rounded-2xl border">
        <button
          type="button"
          aria-expanded={showPlan}
          aria-controls="technical-plan"
          onClick={() => setShowPlan((v) => !v)}
          className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left text-sm font-medium"
        >
          <span>
            View full technical plan{" "}
            <span className="font-normal text-muted-foreground">
              (questions, subtasks, sources, verification, limits, risks)
            </span>
          </span>
          <ChevronDown className={`size-4 shrink-0 text-muted-foreground transition-transform ${showPlan ? "rotate-180" : ""}`} aria-hidden />
        </button>
        {showPlan ? (
          <div ref={planRef} id="technical-plan" className="border-t px-4 py-4">
            <PlanView plan={plan} />
          </div>
        ) : null}
      </div>

      <ConfirmDialog
        open={confirming}
        onOpenChange={(open) => {
          if (!approveRun.isPending) setConfirming(open);
        }}
        title={mode === "repeat" ? "Approve, run now and repeat?" : "Approve and run now?"}
        description="Approving locks this plan version. The run uses your AI provider keys and stops at the first limit it reaches."
        confirmLabel={mode === "repeat" ? "Approve, run & repeat" : "Approve & run"}
        pendingLabel="Starting…"
        pending={approveRun.isPending}
        onConfirm={() =>
          approveRun.mutate(planned?.value ?? null, {
            onSuccess: (run) => {
              setConfirming(false);
              router.push(runHref(task.id, run.id));
            },
            onError: () => setConfirming(false),
          })
        }
      >
        <ul className="space-y-1 rounded-lg border bg-muted/40 p-3 text-[13px]">
          <li>At most {c.limits.max_execution_minutes} minutes</li>
          <li>At most ${c.limits.max_ai_cost_usd.toFixed(2)} of AI cost</li>
          <li>At most {c.limits.max_target_entities} entities</li>
          {planned?.value ? (
            <li>
              Then {describeInterval(planned.value.interval_minutes).toLowerCase()}, {describeRuns(planned.value.max_runs)}
            </li>
          ) : null}
        </ul>
      </ConfirmDialog>
    </div>
  );
}
