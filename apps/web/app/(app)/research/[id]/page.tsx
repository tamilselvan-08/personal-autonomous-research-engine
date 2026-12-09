"use client";

import { Lock, Pencil, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState, Skeleton } from "@/components/ui/misc";
import { PlanPanel } from "@/features/plans/plan-panel";
import { RunControls } from "@/features/runs/run-controls";
import { DeleteTaskDialog } from "@/features/tasks/delete-task-dialog";
import { useTask } from "@/features/tasks/hooks";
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

function HintsCard({ hints }: { hints: ResearchTask["hints"] }) {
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
  if (!rows.length) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Planning hints</CardTitle>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-4 sm:grid-cols-2">
          {rows.map(([label, value]) => (
            <Meta key={label} label={label}>
              {value}
            </Meta>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}

export default function TaskDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const task = useTask(id);
  const [confirmDelete, setConfirmDelete] = useState(false);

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
              <CardTitle>Objective</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="whitespace-pre-wrap text-sm leading-relaxed">{t.objective}</p>
            </CardContent>
          </Card>
          {t.description ? (
            <Card>
              <CardHeader>
                <CardTitle>Notes</CardTitle>
              </CardHeader>
              <CardContent>
                <p className="whitespace-pre-wrap text-sm leading-relaxed text-muted-foreground">
                  {t.description}
                </p>
              </CardContent>
            </Card>
          ) : null}
          <HintsCard hints={t.hints} />
          <RunControls task={t} />
          <PlanPanel task={t} />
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
    </>
  );
}
