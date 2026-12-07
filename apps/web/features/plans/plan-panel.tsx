"use client";

import { ClipboardCheck, History, RefreshCw, Sparkles } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, NativeSelect, Textarea } from "@/components/ui/input";
import { ErrorState, Skeleton, Spinner } from "@/components/ui/misc";
import { useGeneratePlan, usePlan, usePlanVersions, useRegeneratePlan } from "@/features/plans/hooks";
import { PlanView } from "@/features/plans/plan-view";
import { ApiError, errorMessage } from "@/lib/api-client";
import { planStatusMeta } from "@/features/plans/status";
import { formatDateTime } from "@/lib/utils";
import type { ResearchPlanSummary, ResearchTask } from "@/types/api";

const PLANNABLE = new Set(["draft", "awaiting_approval"]);
export const FEEDBACK_MAX = 2000;

/** Error shown after a failed generation, with a way to fix configuration problems. */
export function GenerationError({ error }: { error: unknown }) {
  const code = error instanceof ApiError ? error.code : null;
  const needsSetup =
    code === "PLANNER_NOT_CONFIGURED" ||
    code === "PLANNER_PROVIDER_ERROR" ||
    code === "PLANNER_UNAVAILABLE" ||
    code === "PLAN_TASK_MISMATCH";
  return (
    <div role="alert" className="space-y-1 rounded-md border border-destructive/30 bg-destructive/10 p-3 text-[13px]">
      <p className="font-medium text-destructive">The plan could not be generated.</p>
      <p>{errorMessage(error)}</p>
      {needsSetup ? (
        <p>
          <Link href="/ai-providers" className="font-medium underline underline-offset-2">
            Open AI Providers
          </Link>{" "}
          to check the planner model.
        </p>
      ) : null}
    </div>
  );
}

function Generating({ regenerating }: { regenerating?: boolean }) {
  return (
    <div role="status" className="flex items-start gap-3 rounded-md border bg-muted/40 p-4">
      <Spinner className="mt-0.5" />
      <div className="space-y-0.5 text-[13px]">
        <p className="font-medium">{regenerating ? "Generating a new version…" : "Generating the research plan…"}</p>
        <p className="text-muted-foreground">
          Your planner model is writing the plan, and PARE then checks it. This can take a minute.
          No research runs.
        </p>
      </div>
    </div>
  );
}

function RegenerateDialog({
  open,
  onOpenChange,
  nextVersion,
  pending,
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  nextVersion: number;
  pending: boolean;
  onSubmit: (feedback: string) => void;
}) {
  const [feedback, setFeedback] = useState("");
  const tooLong = feedback.length > FEEDBACK_MAX;
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!tooLong) onSubmit(feedback.trim());
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>Regenerate the plan</DialogTitle>
            <DialogDescription>
              This creates version {nextVersion}. Earlier versions are kept and stay available in
              the version history.
            </DialogDescription>
          </DialogHeader>
          <Field
            id="plan-feedback"
            label="What should change?"
            error={tooLong ? `Keep it under ${FEEDBACK_MAX} characters.` : undefined}
            hint="Optional, e.g. “Add GitHub stars as a field” or “Focus on companies founded after 2020”."
          >
            <Textarea
              id="plan-feedback"
              rows={4}
              value={feedback}
              onChange={(e) => setFeedback(e.target.value)}
              aria-invalid={tooLong}
            />
          </Field>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={pending || tooLong}>
              <RefreshCw /> Regenerate
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function VersionPicker({
  versions,
  value,
  onChange,
}: {
  versions: ResearchPlanSummary[];
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <label className="flex min-w-0 flex-1 items-center gap-2 text-[13px] sm:flex-none">
      <History className="size-3.5 text-muted-foreground" aria-hidden />
      <span className="sr-only">Plan version</span>
      <NativeSelect
        aria-label="Plan version"
        className="h-8 w-full min-w-0 truncate sm:w-auto sm:max-w-72"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        {versions.map((v, i) => (
          <option key={v.id} value={v.id}>
            Version {v.version}
            {i === 0 ? " (latest)" : ""} · {formatDateTime(v.created_at)}
          </option>
        ))}
      </NativeSelect>
    </label>
  );
}

export function PlanPanel({ task }: { task: ResearchTask }) {
  const generatingElsewhere = task.status === "planning";
  const versions = usePlanVersions(task.id, generatingElsewhere);
  const latestId = versions.data?.[0]?.id ?? null;
  // A choice made in the version picker applies until a newer version appears.
  const [choice, setChoice] = useState<{ latestId: string | null; planId: string } | null>(null);
  const planId = choice && choice.latestId === latestId ? choice.planId : latestId;
  const setSelectedId = (id: string) => setChoice({ latestId, planId: id });
  const plan = usePlan(planId);
  const generate = useGeneratePlan(task.id);
  const regenerate = useRegeneratePlan(task.id);
  const [regenOpen, setRegenOpen] = useState(false);

  const busy = generate.isPending || regenerate.isPending;
  const canPlan = PLANNABLE.has(task.status) && !busy;
  const lastError = generate.error ?? regenerate.error;

  const header = (
    <CardHeader className="sm:flex-row sm:items-start sm:justify-between">
      <div className="space-y-1">
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="size-4 text-muted-foreground" aria-hidden /> Research plan
        </CardTitle>
        <CardDescription>
          Generated by your planner model and checked by PARE. Generating a plan never starts
          research.
        </CardDescription>
      </div>
    </CardHeader>
  );

  if (versions.isPending) {
    return (
      <Card>
        {header}
        <CardContent>
          <Skeleton className="h-24 w-full" />
        </CardContent>
      </Card>
    );
  }
  if (versions.isError) {
    return (
      <Card>
        {header}
        <CardContent>
          <ErrorState message={errorMessage(versions.error)} onRetry={() => void versions.refetch()} />
        </CardContent>
      </Card>
    );
  }

  const list = versions.data;
  const latest = list[0];
  if (!latest) {
    return (
      <Card>
        {header}
        <CardContent className="space-y-4">
          {busy || generatingElsewhere ? (
            <Generating />
          ) : (
            <div className="space-y-3">
              <p className="text-sm text-muted-foreground">
                PARE will turn this objective into a structured plan — questions, fields, subtasks,
                sources, verification rules, limits and estimates — for you to review. It uses
                the model chosen for the <strong>Planner</strong> role in AI Providers.
              </p>
              <Button onClick={() => generate.mutate(undefined)} disabled={!canPlan}>
                <Sparkles /> Generate Research Plan
              </Button>
              {!PLANNABLE.has(task.status) ? (
                <p className="text-[13px] text-muted-foreground">
                  A plan can&apos;t be generated while the task is {task.status.replace("_", " ")}.
                </p>
              ) : null}
            </div>
          )}
          {lastError && !busy ? <GenerationError error={lastError} /> : null}
        </CardContent>
      </Card>
    );
  }

  const current = plan.data;
  return (
    <Card>
      {header}
      <CardContent className="space-y-5">
        <div className="flex flex-col gap-3 rounded-md border p-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 space-y-1">
            <p className="truncate text-sm font-semibold">{current?.content.title ?? latest.title}</p>
            <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-muted-foreground">
              {current ? (
                <Badge tone={planStatusMeta(current.status).tone}>{planStatusMeta(current.status).label}</Badge>
              ) : null}
              {current ? (
                <>
                  <span>Version {current.version}</span>
                  <span aria-hidden>·</span>
                  <span>{formatDateTime(current.created_at)}</span>
                  <span aria-hidden>·</span>
                  <span>
                    {current.planner_provider} / <code>{current.planner_model}</code>
                    {current.routing_role === "default" ? " (default chain)" : ""}
                  </span>
                </>
              ) : null}
            </div>
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-2 sm:shrink-0">
            <VersionPicker versions={list} value={planId ?? latest.id} onChange={setSelectedId} />
            <Button size="sm" asChild>
              <Link href={`/research/${task.id}/plans/${planId ?? latest.id}`}>
                <ClipboardCheck /> Review plan
              </Link>
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={!canPlan}
              onClick={() => setRegenOpen(true)}
              title={PLANNABLE.has(task.status) ? undefined : "Only draft tasks or plans awaiting approval can be regenerated"}
            >
              <RefreshCw /> Regenerate
            </Button>
          </div>
        </div>

        {busy || generatingElsewhere ? <Generating regenerating /> : null}
        {lastError && !busy ? <GenerationError error={lastError} /> : null}
        {current?.feedback ? (
          <p className="text-[13px] text-muted-foreground">
            Regenerated with your feedback: “{current.feedback}”
          </p>
        ) : null}

        {plan.isPending ? (
          <Skeleton className="h-64 w-full" />
        ) : plan.isError ? (
          <ErrorState message={errorMessage(plan.error)} onRetry={() => void plan.refetch()} />
        ) : current ? (
          <PlanView plan={current} />
        ) : null}

        <p className="border-t pt-4 text-[12px] text-muted-foreground">
          Review, edit, compare and approve the plan on its review page. Running research arrives
          in a later release. Plan hash{" "}
          <code title={current?.content_hash}>{current?.content_hash.slice(0, 12)}</code>
        </p>
      </CardContent>
      <RegenerateDialog
        open={regenOpen}
        onOpenChange={setRegenOpen}
        nextVersion={latest.version + 1}
        pending={busy}
        onSubmit={(feedback) => {
          setRegenOpen(false);
          regenerate.mutate({ planId: planId ?? latest.id, feedback: feedback || undefined });
        }}
      />
    </Card>
  );
}
