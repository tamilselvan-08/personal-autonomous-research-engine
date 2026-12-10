"use client";

import { FileText, ListChecks, Play, ShieldCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { ErrorState, Skeleton } from "@/components/ui/misc";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  isTerminal,
  useRun,
  useRunEvents,
  useRunReport,
  useStartRun,
} from "@/features/runs/hooks";
import { CancelRunButton } from "@/features/runs/cancel-run";
import { runError } from "@/features/runs/labels";
import { ReportExportMenu } from "@/features/runs/report-export";
import { ReportMarkdown } from "@/features/runs/report-markdown";
import { RunClaims } from "@/features/runs/run-claims";
import { runHref } from "@/features/runs/run-controls";
import { RunProgress } from "@/features/runs/run-progress";
import { RunSources } from "@/features/runs/run-sources";
import { useTask } from "@/features/tasks/hooks";
import { ApiError, errorMessage } from "@/lib/api-client";
import { useStaggerIn } from "@/lib/motion";
import { formatDateTime } from "@/lib/utils";
import type { Run } from "@/types/api";

type Tab = "report" | "sources" | "claims";

function ReportPanel({ run, onCite }: { run: Run; onCite: (id: string) => void }) {
  const report = useRunReport(run.id, run.report_id);
  if (!run.report_id) {
    return (
      <p className="text-sm text-muted-foreground">
        {run.status === "failed"
          ? `No report was saved. ${runError(run.error_code) ?? ""}`
          : run.status === "cancelled"
            ? "This run was cancelled, so no report was written."
            : isTerminal(run.status)
            ? "This run has no report."
            : "The report appears here when the run finishes."}
      </p>
    );
  }
  if (report.isPending) return <Skeleton className="h-48 w-full" />;
  if (report.isError) return <p className="text-sm text-destructive">{errorMessage(report.error)}</p>;
  const r = report.data;
  return (
    <article aria-label="Report" className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="flex items-center gap-1.5 text-[13px] text-muted-foreground">
          <ShieldCheck className="size-3.5 text-success" aria-hidden />
          Every citation and link passed the Citation Guard · {formatDateTime(r.created_at)}
          {r.model_identifier ? ` · ${r.model_identifier}` : ""}
        </p>
        <ReportExportMenu runId={run.id} />
      </div>
      <ReportMarkdown
        content={r.content_markdown}
        citable={new Set(r.sources.map((s) => s.id))}
        onCite={onCite}
      />
    </article>
  );
}

export function RunView({ taskId, runId }: { taskId: string; runId: string }) {
  const router = useRouter();
  const connection = useRunEvents(runId);
  const run = useRun(runId, connection === "polling");
  const task = useTask(taskId);
  const again = useStartRun(taskId);
  const [tab, setTab] = useState<Tab | null>(null);
  const [highlight, setHighlight] = useState<string | null>(null);
  const panels = useRef<HTMLDivElement>(null);
  useStaggerIn(panels, [run.isSuccess], ":scope > *");

  if (run.isPending) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-72" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }
  if (run.isError) {
    const notFound = run.error instanceof ApiError && run.error.status === 404;
    return (
      <ErrorState
        title={notFound ? "Run not found" : "Couldn't load this run"}
        message={notFound ? "It may have been deleted with its task." : errorMessage(run.error)}
        onRetry={notFound ? undefined : () => void run.refetch()}
      />
    );
  }

  const r = run.data;
  const active: Tab = tab ?? (r.report_id ? "report" : "sources");
  const cite = (id: string) => {
    setTab("sources");
    setHighlight(id);
  };

  return (
    <>
      <PageHeader
        title={task.data ? `Run · ${task.data.title}` : "Run"}
        description={`Started ${formatDateTime(r.started_at ?? r.created_at)} · plan version ${r.plan_version}`}
        breadcrumb={{ href: `/research/${taskId}`, label: task.data?.title ?? "Research task" }}
        actions={
          isTerminal(r.status) ? (
            <Button
              variant="outline"
              disabled={again.isPending}
              onClick={() =>
                again.mutate(undefined, {
                  onSuccess: (next) => router.push(runHref(taskId, next.id)),
                })
              }
            >
              <Play /> {again.isPending ? "Starting…" : "Run again"}
            </Button>
          ) : (
            <CancelRunButton
              runId={r.id}
              taskId={taskId}
              scheduled={!!task.data?.schedule_interval_minutes}
            />
          )
        }
      />
      {again.isError ? (
        <p role="alert" className="mb-4 text-sm text-destructive">
          {errorMessage(again.error)}
        </p>
      ) : null}

      <div ref={panels} className="grid gap-6 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <Card className="h-fit lg:sticky lg:top-4">
          <CardContent>
            <RunProgress run={r} connection={connection} />
          </CardContent>
        </Card>

        <Card className="min-w-0">
          <CardContent>
            <Tabs value={active} onValueChange={(v) => setTab(v as Tab)}>
              <TabsList aria-label="Run results">
                <TabsTrigger value="report">
                  <FileText className="size-3.5" aria-hidden /> Report
                </TabsTrigger>
                <TabsTrigger value="sources">
                  Sources ({r.sources.captured ?? 0})
                </TabsTrigger>
                <TabsTrigger value="claims">
                  <ListChecks className="size-3.5" aria-hidden /> Claims ({r.claims.supported})
                </TabsTrigger>
              </TabsList>
              <TabsContent value="report">
                <ReportPanel run={r} onCite={cite} />
              </TabsContent>
              <TabsContent value="sources">
                <RunSources runId={runId} highlight={highlight} />
              </TabsContent>
              <TabsContent value="claims">
                <RunClaims runId={runId} onCite={cite} />
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
