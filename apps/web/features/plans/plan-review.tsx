"use client";

import {
  CheckCircle2,
  GitCompare,
  History,
  Pencil,
  PlayCircle,
  ShieldCheck,
  ShieldOff,
  ThumbsDown,
  Undo2,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent, type ReactNode } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import { PlanDiffView } from "@/features/plans/plan-diff-view";
import { PlanEditor } from "@/features/plans/plan-editor";
import { PlanView } from "@/features/plans/plan-view";
import {
  useApprovalHistory,
  useApprovePlan,
  usePlanCompare,
  usePlanReview,
  usePlanVersionList,
  useReviewDecision,
  useReviewHistory,
  useRevokeApproval,
  useSavePlanEdit,
} from "@/features/plans/review-hooks";
import { EVENT_LABELS, planStatusMeta, shortHash } from "@/features/plans/status";
import { ApiError, errorMessage } from "@/lib/api-client";
import { formatDateTime } from "@/lib/utils";
import type { PlanApproval, PlanReview, PlanVersion } from "@/types/api";

type Tab = "plan" | "compare" | "history";

/** Validation problems from a failed save: plan rules and schema errors. */
export function problemsOf(error: unknown): string[] {
  if (!(error instanceof ApiError)) return [];
  const problems = error.details.problems;
  if (Array.isArray(problems)) return problems.map(String);
  if (error.fieldErrors.length) {
    return error.fieldErrors.map((f) => `${f.loc.filter((p) => p !== "body").join(" › ")}: ${f.msg}`);
  }
  return [];
}

function Meta({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="text-[13px]">{children}</dd>
    </div>
  );
}

// --- dialogs ---------------------------------------------------------------------------

export function ApproveDialog({
  review,
  open,
  onOpenChange,
  pending,
  error,
  onConfirm,
}: {
  review: PlanReview;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  pending: boolean;
  error: unknown;
  onConfirm: () => void;
}) {
  const plan = review.plan;
  const c = plan.content;
  const v = c.verification_strategy;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Approve research plan?</DialogTitle>
          <DialogDescription>
            You are approving <strong>this exact version</strong>. Any later change creates a new
            version that needs its own approval. Approving does not start research.
          </DialogDescription>
        </DialogHeader>
        <dl className="grid grid-cols-2 gap-3 rounded-md border p-3" aria-label="Approval summary">
          <Meta label="Research task">{review.task_title}</Meta>
          <Meta label="Plan version">
            Version {plan.version} · <code>{shortHash(plan.content_hash)}</code>
          </Meta>
          <Meta label="Research questions">{c.research_questions.length}</Meta>
          <Meta label="Subtasks">{c.subtasks.length}</Meta>
          <Meta label="Target entities">{c.scope.target_entity_count ?? "Not specified"}</Meta>
          <Meta label="Max entities">{c.limits.max_target_entities}</Meta>
          <Meta label="Pages per entity">{c.limits.max_pages_per_entity}</Meta>
          <Meta label="Time limit">{c.limits.max_execution_minutes} min</Meta>
          <Meta label="AI cost limit">${c.limits.max_ai_cost_usd.toFixed(2)}</Meta>
          <Meta label="Verification">
            {v.min_independent_sources} independent source{v.min_independent_sources === 1 ? "" : "s"} for{" "}
            {v.fields_requiring_verification.length || "no"} field{v.fields_requiring_verification.length === 1 ? "" : "s"}
          </Meta>
        </dl>
        {error ? (
          <p role="alert" className="text-[13px] text-destructive">
            {errorMessage(error)}
          </p>
        ) : null}
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={pending}>
            Cancel
          </Button>
          <Button type="button" onClick={onConfirm} disabled={pending}>
            {pending ? <Spinner /> : <ShieldCheck />} Approve version {plan.version}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function TextDialog({
  open,
  onOpenChange,
  title,
  description,
  label,
  confirmLabel,
  destructive,
  pending,
  error,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: ReactNode;
  label: string;
  confirmLabel: string;
  destructive?: boolean;
  pending: boolean;
  error: unknown;
  onConfirm: (text: string) => void;
}) {
  const [text, setText] = useState("");
  function submit(e: FormEvent) {
    e.preventDefault();
    if (!pending) onConfirm(text.trim());
  }
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </DialogHeader>
          <Field id="dialog-text" label={label} hint="Optional.">
            <Textarea id="dialog-text" rows={3} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} />
          </Field>
          {error ? (
            <p role="alert" className="text-[13px] text-destructive">
              {errorMessage(error)}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={pending}>
              Cancel
            </Button>
            <Button type="submit" variant={destructive ? "destructive" : "default"} disabled={pending}>
              {pending ? <Spinner /> : null} {confirmLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// --- history & compare -----------------------------------------------------------------

function ApprovalRow({ a }: { a: PlanApproval }) {
  const tone = a.status === "active" ? "success" : a.status === "revoked" ? "warning" : "neutral";
  return (
    <li className="space-y-1 rounded-md border p-3 text-[13px]">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Version {a.plan_version}</span>
        <Badge tone={tone}>{a.status}</Badge>
        <code className="text-[12px] text-muted-foreground">{shortHash(a.content_hash)}</code>
      </div>
      <p>
        Approved {formatDateTime(a.approved_at)}
        {a.approved_by_name ? ` by ${a.approved_by_name}` : ""}
      </p>
      {a.revoked_at ? (
        <p>
          Revoked {formatDateTime(a.revoked_at)}
          {a.revoked_by_name ? ` by ${a.revoked_by_name}` : ""}
          {a.revocation_reason ? ` — “${a.revocation_reason}”` : ""}
        </p>
      ) : null}
      {a.superseded_at ? <p>Replaced by a newer version {formatDateTime(a.superseded_at)}</p> : null}
    </li>
  );
}

export function HistoryPanel({ planId }: { planId: string }) {
  const approvals = useApprovalHistory(planId);
  const events = useReviewHistory(planId);
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <section className="space-y-3" aria-label="Approval history">
        <h3 className="text-sm font-semibold">Approval history</h3>
        {approvals.isPending ? (
          <Skeleton className="h-20 w-full" />
        ) : approvals.isError ? (
          <ErrorState message={errorMessage(approvals.error)} />
        ) : approvals.data.length ? (
          <ul className="space-y-2">
            {approvals.data.map((a) => (
              <ApprovalRow key={a.id} a={a} />
            ))}
          </ul>
        ) : (
          <p className="text-[13px] text-muted-foreground">No version has been approved yet.</p>
        )}
      </section>
      <section className="space-y-3" aria-label="Review history">
        <h3 className="text-sm font-semibold">Review history</h3>
        {events.isPending ? (
          <Skeleton className="h-20 w-full" />
        ) : events.isError ? (
          <ErrorState message={errorMessage(events.error)} />
        ) : (
          <ol className="space-y-2">
            {events.data.map((e) => {
              const note = e.details.comment ?? e.details.reason ?? e.details.change_summary;
              return (
                <li key={e.id} className="border-l-2 pl-3 text-[13px]">
                  <p>
                    <span className="font-medium">{EVENT_LABELS[e.action] ?? e.action}</span>
                    {e.plan_version ? ` · version ${e.plan_version}` : ""}
                  </p>
                  <p className="text-[12px] text-muted-foreground">
                    {formatDateTime(e.created_at)}
                    {e.actor_name ? ` · ${e.actor_name}` : ""}
                  </p>
                  {note ? <p className="text-[12px]">“{String(note)}”</p> : null}
                </li>
              );
            })}
          </ol>
        )}
      </section>
    </div>
  );
}

export function ComparePanel({ current, versions }: { current: PlanVersion | undefined; versions: PlanVersion[] }) {
  const defaultFrom = versions.find((v) => current && v.version < current.version)?.id ?? null;
  const [toId, setToId] = useState<string | null>(current?.id ?? null);
  const [fromId, setFromId] = useState<string | null>(defaultFrom);
  const diff = usePlanCompare(toId, fromId);
  if (versions.length < 2) {
    return <p className="text-sm text-muted-foreground">There is only one version so far.</p>;
  }
  const label = (id: string | null) => versions.find((v) => v.id === id)?.version ?? 0;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Field id="compare-from" label="Compare version">
          <NativeSelect id="compare-from" value={fromId ?? ""} onChange={(e) => setFromId(e.target.value)}>
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                Version {v.version}
              </option>
            ))}
          </NativeSelect>
        </Field>
        <Field id="compare-to" label="with version">
          <NativeSelect id="compare-to" value={toId ?? ""} onChange={(e) => setToId(e.target.value)}>
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                Version {v.version}
              </option>
            ))}
          </NativeSelect>
        </Field>
      </div>
      {fromId === toId ? (
        <p className="text-sm text-muted-foreground">Choose two different versions.</p>
      ) : diff.isPending ? (
        <Skeleton className="h-32 w-full" />
      ) : diff.isError ? (
        <ErrorState message={errorMessage(diff.error)} />
      ) : (
        <PlanDiffView diff={diff.data} fromVersion={label(fromId)} toVersion={label(toId)} />
      )}
    </div>
  );
}

// --- the page --------------------------------------------------------------------------

export function PlanReviewScreen({ taskId, planId }: { taskId: string; planId: string }) {
  const router = useRouter();
  const review = usePlanReview(planId);
  const versions = usePlanVersionList(planId);
  const decision = useReviewDecision(planId, taskId);
  const save = useSavePlanEdit(planId, taskId);
  const approve = useApprovePlan(planId, taskId);
  const revoke = useRevokeApproval(planId, taskId);
  const [tab, setTab] = useState<Tab>("plan");
  const [editing, setEditing] = useState(false);
  const [dialog, setDialog] = useState<"approve" | "revoke" | "request_changes" | "reject" | null>(null);

  if (review.isPending) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-72" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }
  if (review.isError) {
    const notFound = review.error instanceof ApiError && review.error.status === 404;
    return (
      <ErrorState
        title={notFound ? "Plan not found" : "Couldn't load this plan"}
        message={notFound ? "It may have been deleted." : errorMessage(review.error)}
        onRetry={notFound ? undefined : () => void review.refetch()}
      />
    );
  }

  const r = review.data;
  const plan = r.plan;
  const meta = planStatusMeta(plan.status);
  const can = new Set(r.allowed_actions);
  const busy = decision.isPending || approve.isPending || revoke.isPending || save.isPending;
  const versionList = versions.data ?? [];
  const actionError = decision.error ?? revoke.error;

  const decide = (action: "start_review" | "request_changes" | "reject", comment?: string) =>
    decision.mutate(
      { action, expected_status: plan.status, comment: comment || null },
      {
        onSuccess: () => {
          setDialog(null);
          toast.success(
            action === "start_review" ? "Review started" : action === "reject" ? "Plan rejected" : "Changes requested",
          );
        },
      },
    );

  return (
    <>
      <PageHeader
        title={r.task_title}
        breadcrumb={{ href: `/research/${taskId}`, label: "Research task" }}
      />

      {!plan.is_latest ? (
        <div role="note" className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-md border bg-muted/50 p-3 text-[13px]">
          <span>
            You are viewing <strong>version {plan.version}</strong>, an earlier version. It is kept
            unchanged for reference.
          </span>
          {versionList[0] ? (
            <Button asChild size="sm" variant="outline">
              <Link href={`/research/${taskId}/plans/${versionList[0].id}`}>Open latest (version {r.latest_version})</Link>
            </Button>
          ) : null}
        </div>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_19rem]">
        <div className="min-w-0 space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>Original objective</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="whitespace-pre-wrap text-sm leading-relaxed">{r.task_objective}</p>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="space-y-5 pt-5">
              <div role="tablist" aria-label="Plan views" className="flex flex-wrap gap-1 border-b pb-2">
                {(
                  [
                    ["plan", "Plan", ShieldCheck],
                    ["compare", "Compare versions", GitCompare],
                    ["history", "History", History],
                  ] as const
                ).map(([key, label, Icon]) => (
                  <Button
                    key={key}
                    role="tab"
                    aria-selected={tab === key}
                    size="sm"
                    variant={tab === key ? "secondary" : "ghost"}
                    onClick={() => {
                      setTab(key);
                      setEditing(false);
                    }}
                  >
                    <Icon /> {label}
                  </Button>
                ))}
              </div>

              {actionError && !busy ? (
                <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 p-3 text-[13px] text-destructive">
                  {errorMessage(actionError)}
                </p>
              ) : null}

              {tab === "plan" ? (
                editing ? (
                  <PlanEditor
                    initial={plan.content}
                    hints={r.task_hints}
                    pending={save.isPending}
                    problems={problemsOf(save.error)}
                    onCancel={() => {
                      setEditing(false);
                      save.reset();
                    }}
                    onSave={(edited, summary) =>
                      save.mutate(
                        { base_content_hash: plan.content_hash, plan: edited, change_summary: summary || null },
                        {
                          onSuccess: (created) => {
                            toast.success(`Saved as version ${created.version}`);
                            setEditing(false);
                            router.push(`/research/${taskId}/plans/${created.id}`);
                          },
                          onError: (e) => {
                            if (!problemsOf(e).length) toast.error(errorMessage(e));
                          },
                        },
                      )
                    }
                  />
                ) : (
                  <PlanView plan={plan} />
                )
              ) : tab === "compare" ? (
                <ComparePanel current={versionList.find((v) => v.id === plan.id)} versions={versionList} />
              ) : (
                <HistoryPanel planId={planId} />
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          <Card className="h-fit">
            <CardContent className="space-y-4 pt-5">
              <div className="space-y-1.5">
                <Badge tone={meta.tone}>{meta.label}</Badge>
                <p className="text-[13px] text-muted-foreground">{meta.hint}</p>
              </div>
              <dl className="space-y-3">
                <Meta label="Plan version">
                  <NativeSelect
                    aria-label="Plan version"
                    className="h-8"
                    value={plan.id}
                    onChange={(e) => router.push(`/research/${taskId}/plans/${e.target.value}`)}
                  >
                    {(versionList.length ? versionList : [{ ...plan, is_latest: true } as unknown as PlanVersion]).map((v) => (
                      <option key={v.id} value={v.id}>
                        Version {v.version}
                        {v.is_latest ? " (latest)" : ""} · {planStatusMeta(v.status).label}
                      </option>
                    ))}
                  </NativeSelect>
                </Meta>
                <Meta label="Generated">{formatDateTime(plan.created_at)}</Meta>
                <Meta label="Last modified">{formatDateTime(r.status_changed_at)}</Meta>
                <Meta label="Planner">
                  {plan.source === "edited" ? "Edited by you, from " : ""}
                  {plan.planner_provider} / <code>{plan.planner_model}</code>
                </Meta>
                <Meta label="Content hash">
                  <code title={plan.content_hash}>{shortHash(plan.content_hash)}</code>
                </Meta>
              </dl>

              <div className="flex flex-col gap-2" aria-label="Review actions">
                {can.has("approve") ? (
                  <Button onClick={() => setDialog("approve")} disabled={busy}>
                    <CheckCircle2 /> Approve Research Plan
                  </Button>
                ) : null}
                {can.has("start_review") ? (
                  <Button variant={can.has("approve") ? "outline" : "default"} onClick={() => decide("start_review")} disabled={busy}>
                    <PlayCircle /> Start review
                  </Button>
                ) : null}
                {can.has("edit") && !editing ? (
                  <Button
                    variant="outline"
                    onClick={() => {
                      setTab("plan");
                      setEditing(true);
                    }}
                    disabled={busy}
                  >
                    <Pencil /> Edit plan
                  </Button>
                ) : null}
                {can.has("request_changes") ? (
                  <Button variant="outline" onClick={() => setDialog("request_changes")} disabled={busy}>
                    <Undo2 /> Request changes
                  </Button>
                ) : null}
                {can.has("reject") ? (
                  <Button variant="outline" className="text-destructive hover:text-destructive" onClick={() => setDialog("reject")} disabled={busy}>
                    <ThumbsDown /> Reject
                  </Button>
                ) : null}
                {can.has("revoke_approval") && r.active_approval ? (
                  <Button variant="outline" className="text-destructive hover:text-destructive" onClick={() => setDialog("revoke")} disabled={busy}>
                    <ShieldOff /> Revoke approval
                  </Button>
                ) : null}
                {can.has("edit") && plan.status === "approved" ? (
                  <p className="text-[12px] text-muted-foreground">
                    Editing an approved plan creates a new version and withdraws this approval.
                  </p>
                ) : null}
              </div>
            </CardContent>
          </Card>

          <Card className="h-fit" aria-label="Execution eligibility">
            <CardContent className="space-y-2 pt-5 text-[13px]">
              <p className="font-medium">Execution eligibility</p>
              {r.eligibility.eligible ? (
                <p className="text-success">
                  Eligible: version {r.eligibility.plan_version} is approved and unchanged. Running
                  research arrives in a later release.
                </p>
              ) : (
                <ul className="list-disc space-y-0.5 pl-4 text-muted-foreground">
                  {r.eligibility.reasons.map((reason) => (
                    <li key={reason.code}>{reason.message}</li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      <ApproveDialog
        review={r}
        open={dialog === "approve"}
        onOpenChange={(open) => {
          setDialog(open ? "approve" : null);
          if (!open) approve.reset();
        }}
        pending={approve.isPending}
        error={approve.error}
        onConfirm={() =>
          approve.mutate(
            { plan_version: plan.version, content_hash: plan.content_hash },
            {
              onSuccess: () => {
                setDialog(null);
                toast.success(`Version ${plan.version} approved`);
              },
            },
          )
        }
      />
      <TextDialog
        open={dialog === "revoke"}
        onOpenChange={(open) => setDialog(open ? "revoke" : null)}
        title="Revoke approval?"
        description={
          <>
            Version {plan.version} will no longer be approved or eligible for execution. The approval
            record is kept in the history.
          </>
        }
        label="Reason"
        confirmLabel="Revoke approval"
        destructive
        pending={revoke.isPending}
        error={revoke.error}
        onConfirm={(reason) =>
          r.active_approval &&
          revoke.mutate(
            { approval_id: r.active_approval.id, reason: reason || null },
            {
              onSuccess: () => {
                setDialog(null);
                toast.success("Approval revoked");
              },
            },
          )
        }
      />
      <TextDialog
        open={dialog === "request_changes"}
        onOpenChange={(open) => setDialog(open ? "request_changes" : null)}
        title="Request changes"
        description="Mark this version as needing changes. Then edit it or regenerate it to create a new version."
        label="What needs to change?"
        confirmLabel="Request changes"
        pending={decision.isPending}
        error={decision.error}
        onConfirm={(comment) => decide("request_changes", comment)}
      />
      <TextDialog
        open={dialog === "reject"}
        onOpenChange={(open) => setDialog(open ? "reject" : null)}
        title="Reject this version?"
        description="A rejected version can't be approved. You can still edit or regenerate the plan to create a new version."
        label="Reason"
        confirmLabel="Reject version"
        destructive
        pending={decision.isPending}
        error={decision.error}
        onConfirm={(comment) => decide("reject", comment)}
      />
    </>
  );
}
