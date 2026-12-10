"use client";

import { ChevronDown, FolderInput, Lock, MoreHorizontal, Pencil, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useMemo, useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ErrorState, Skeleton } from "@/components/ui/misc";
import { PlanPanel } from "@/features/plans/plan-panel";
import { RunControls } from "@/features/runs/run-controls";
import { choiceFromParams } from "@/features/runs/schedule-presets";
import { DeleteTaskDialog } from "@/features/tasks/delete-task-dialog";
import { useTask } from "@/features/tasks/hooks";
import { MoveTaskDialog } from "@/features/tasks/move-task-dialog";
import { StatusBadge } from "@/features/tasks/status-badge";
import { ApiError, errorMessage } from "@/lib/api-client";
import { STATUS_META } from "@/lib/status";
import { formatDateTime } from "@/lib/utils";
import type { ResearchTask } from "@/types/api";

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1">
      <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

function hintRows(hints: ResearchTask["hints"]): [string, React.ReactNode][] {
  const rows: [string, React.ReactNode][] = [];
  if (hints.target_count) rows.push(["Target count", hints.target_count]);
  if (hints.required_fields.length)
    rows.push([
      "Required fields",
      <span key="f" className="flex flex-wrap gap-1">
        {hints.required_fields.map((f) => (
          <code key={f} className="rounded bg-muted px-1.5 py-0.5 text-[12px]">
            {f}
          </code>
        ))}
      </span>,
    ]);
  if (hints.verification_requirements) rows.push(["Verification", hints.verification_requirements]);
  if (hints.scope_constraints) rows.push(["Scope and constraints", hints.scope_constraints]);
  if (hints.max_target_entities) rows.push(["Maximum entities", hints.max_target_entities]);
  if (hints.max_execution_minutes)
    rows.push(["Maximum run time", `${hints.max_execution_minutes} minutes`]);
  if (hints.max_ai_cost_usd != null) rows.push(["Maximum AI cost", `$${hints.max_ai_cost_usd}`]);
  return rows;
}

/** Notes and planning hints, collapsed: they matter less once a plan exists. */
function RequestDetails({ task }: { task: ResearchTask }) {
  const rows = hintRows(task.hints);
  if (!rows.length && !task.description) return null;
  return (
    <details className="group rounded-xl border bg-card shadow-card">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-5 py-3 text-sm font-semibold">
        <span>
          Request details{" "}
          <span className="font-normal text-muted-foreground">
            ({[task.description ? "notes" : null, rows.length ? "planning hints" : null].filter(Boolean).join(", ")})
          </span>
        </span>
        <ChevronDown className="size-4 text-muted-foreground transition-transform group-open:rotate-180" aria-hidden />
      </summary>
      <div className="space-y-4 border-t px-5 py-4">
        {task.description ? (
          <Meta label="Notes">
            <p className="whitespace-pre-wrap leading-relaxed text-muted-foreground">{task.description}</p>
          </Meta>
        ) : null}
        {rows.length ? (
          <dl className="grid gap-4 sm:grid-cols-2">
            {rows.map(([label, value]) => (
              <Meta key={label} label={label}>
                {value}
              </Meta>
            ))}
          </dl>
        ) : null}
      </div>
    </details>
  );
}

const PLAN_FIRST = new Set(["draft", "planning", "awaiting_approval"]);

function TaskDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const params = useSearchParams();
  const autoGenerate = params.get("plan") === "1";
  const every = params.get("every");
  const runs = params.get("runs");
  const initialSchedule = useMemo(() => choiceFromParams(every, runs), [every, runs]);
  // Drop `plan=1` once generation has started, so a reload doesn't start another.
  const onAutoGenerateStarted = useCallback(() => {
    const rest = new URLSearchParams();
    if (every) rest.set("every", every);
    if (runs) rest.set("runs", runs);
    const query = rest.toString();
    router.replace(`/research/${id}${query ? `?${query}` : ""}`, { scroll: false });
  }, [router, id, every, runs]);
  const task = useTask(id);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [moving, setMoving] = useState(false);

  if (task.isPending) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-72" />
        <Skeleton className="h-48 w-full" />
      </div>
    );
  }
  if (task.isError) {
    const notFound = task.error instanceof ApiError && task.error.status === 404;
    return (
      <ErrorState
        title={notFound ? "Research task not found" : "Couldn't load this task"}
        message={notFound ? "It may have been deleted." : errorMessage(task.error)}
        onRetry={notFound ? undefined : () => void task.refetch()}
      />
    );
  }

  const t = task.data;
  return (
    <>
      <PageHeader
        title={t.title}
        breadcrumb={{ href: "/research", label: "Research" }}
        actions={
          <>
            {t.is_editable ? (
              <Button variant="outline" asChild>
                <Link href={`/research/${t.id}/edit`}>
                  <Pencil /> Edit
                </Link>
              </Button>
            ) : null}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="icon" aria-label="More actions">
                  <MoreHorizontal />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => setMoving(true)}>
                  <FolderInput /> Move to project…
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <Button
              variant="outline"
              className="text-destructive hover:text-destructive"
              disabled={!t.is_deletable}
              title={t.is_deletable ? undefined : "Cancel the running research before deleting"}
              onClick={() => setConfirmDelete(true)}
            >
              <Trash2 /> Delete
            </Button>
          </>
        }
      />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0 space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>Your request</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="whitespace-pre-wrap text-sm leading-relaxed">{t.objective}</p>
            </CardContent>
          </Card>
          {PLAN_FIRST.has(t.status) ? (
            <>
              <PlanPanel
                task={t}
                autoGenerate={autoGenerate}
                onAutoGenerateStarted={onAutoGenerateStarted}
                initialSchedule={initialSchedule}
              />
              <RunControls task={t} />
            </>
          ) : (
            <>
              <RunControls task={t} />
              <PlanPanel task={t} />
            </>
          )}
          <RequestDetails task={t} />
        </div>

        <Card className="h-fit">
          <CardContent>
            <dl className="space-y-4">
              <Meta label="Status">
                <div className="space-y-1.5">
                  <StatusBadge status={t.status} />
                  <p className="text-[13px] text-muted-foreground">{STATUS_META[t.status].hint}</p>
                </div>
              </Meta>
              <Meta label="Project">
                {t.project ? (
                  <Link href={`/projects/${t.project.id}`} className="hover:underline">
                    {t.project.name}
                  </Link>
                ) : (
                  <span className="text-muted-foreground">None</span>
                )}
              </Meta>
              <Meta label="Created">{formatDateTime(t.created_at)}</Meta>
              <Meta label="Last updated">{formatDateTime(t.updated_at)}</Meta>
              {!t.is_editable ? (
                <p className="flex items-start gap-2 rounded-md bg-muted p-2 text-[13px] text-muted-foreground">
                  <Lock className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                  This task can&apos;t be edited while it is {t.status.replace("_", " ")}.
                </p>
              ) : null}
            </dl>
          </CardContent>
        </Card>
      </div>

      <DeleteTaskDialog
        task={confirmDelete ? t : null}
        onOpenChange={setConfirmDelete}
        onDeleted={() => router.replace("/research")}
      />
      {moving ? <MoveTaskDialog task={t} open onOpenChange={setMoving} /> : null}
    </>
  );
}

export default function TaskDetailPage() {
  return (
    <Suspense>
      <TaskDetail />
    </Suspense>
  );
}
