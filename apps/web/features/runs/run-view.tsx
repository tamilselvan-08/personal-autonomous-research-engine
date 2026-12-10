"use client";

import { CheckCircle2, ChevronDown, FileText, ListChecks, Play, ShieldCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { ErrorState, Skeleton } from "@/components/ui/misc";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  type Connection,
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
import { ReportThread } from "@/features/runs/report-thread";
import { RunChangesCard } from "@/features/runs/run-changes";
import { RunSwitcher } from "@/features/runs/run-switcher";
import { RunProgress, elapsed } from "@/features/runs/run-progress";
import { RunSources } from "@/features/runs/run-sources";
import { useTask } from "@/features/tasks/hooks";
import { ApiError, errorMessage } from "@/lib/api-client";
import { useEnter, useStaggerIn } from "@/lib/motion";
import { cn, formatDateTime } from "@/lib/utils";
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
  if (report.isError)
    return <p className="text-sm text-destructive">{errorMessage(report.error)}</p>;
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
      {run.status === "completed" ? <ReportThread runId={run.id} onCite={onCite} /> : null}
    </article>
  );
}

/** A finished run's details folded into one line, so the report comes first. */
function CompletedSummary({ run, connection }: { run: Run; connection: Connection }) {
  const [open, setOpen] = useState(false);
  const details = useRef<HTMLDivElement>(null);
  useEnter(details, [open]);
  const took = elapsed(run, new Date());
  const sources = run.sources.captured ?? 0;
  return (
    <div className="space-y-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls="run-details"
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-2 rounded-full border bg-card px-3.5 py-1.5 text-sm shadow-card transition-colors hover:bg-muted"
      >
        <CheckCircle2 className="size-4 text-success" aria-hidden />
        <span>
          Completed{took ? ` in ${took}` : ""} · {sources} {sources === 1 ? "source" : "sources"} ·{" "}
          {run.claims.supported} verified {run.claims.supported === 1 ? "value" : "values"}
        </span>
        <ChevronDown
          className={cn("size-4 text-muted-foreground transition-transform", open && "rotate-180")}
          aria-hidden
        />
      </button>
      {open ? (
        <div ref={details} id="run-details">
          <Card>
            <CardContent>
              <RunProgress run={run} connection={connection} />
            </CardContent>
          </Card>
        </div>
      ) : null}
    </div>
  );
}

const TABS: readonly Tab[] = ["report", "sources", "claims"];

export function RunView({
  taskId,
  runId,
  initialTab,
  initialSource,
}: {
  taskId: string;
  runId: string;
  /** From `?tab=`: open this tab first (used by links from another run's change summary). */
  initialTab?: string | null;
  /** From `?source=S3`: highlight this source. */
  initialSource?: string | null;
}) {
  const router = useRouter();
  const connection = useRunEvents(runId);
  const run = useRun(runId, connection === "polling");
  const task = useTask(taskId);
  const again = useStartRun(taskId);
  const [tab, setTab] = useState<Tab | null>(
    TABS.includes(initialTab as Tab) ? (initialTab as Tab) : null,
  );
  const [highlight, setHighlight] = useState<string | null>(
    initialSource && /^S[1-9][0-9]*$/.test(initialSource) ? initialSource : null,
  );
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
  const completed = r.status === "completed";
  const cite = (id: string) => {
    setTab("sources");
    setHighlight(id);
  };

  return (
    <>
      <PageHeader
        title={task.data ? `Run · ${task.data.title}` : "Run"}
        description={`Started ${formatDateTime(r.started_at ?? r.created_at)} · plan version ${r.plan_version}`}
        breadcrumb={{
          href: `/research/${taskId}`,
          label: task.data?.title ?? "Research task",
        }}
        actions={
          <>
            <RunSwitcher taskId={taskId} runId={r.id} />
            {isTerminal(r.status) ? (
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
            )}
          </>
        }
      />
      {again.isError ? (
        <p role="alert" className="mb-4 text-sm text-destructive">
          {errorMessage(again.error)}
        </p>
      ) : null}

      <div
        ref={panels}
        className={cn("grid gap-6", !completed && "lg:grid-cols-[20rem_minmax(0,1fr)]")}
      >
        {completed ? (
          <CompletedSummary run={r} connection={connection} />
        ) : (
          <Card className="h-fit lg:sticky lg:top-4">
            <CardContent>
              <RunProgress run={r} connection={connection} />
            </CardContent>
          </Card>
        )}

        <Card className="min-w-0">
          <CardContent>
            <Tabs value={active} onValueChange={(v) => setTab(v as Tab)}>
              <TabsList aria-label="Run results">
                <TabsTrigger value="report">
                  <FileText className="size-3.5" aria-hidden /> Report
                </TabsTrigger>
                <TabsTrigger value="sources">Sources ({r.sources.captured ?? 0})</TabsTrigger>
                <TabsTrigger value="claims">
                  <ListChecks className="size-3.5" aria-hidden /> Claims ({r.claims.supported})
                </TabsTrigger>
              </TabsList>
              <TabsContent value="report" className="space-y-4">
                {completed ? <RunChangesCard runId={r.id} taskId={taskId} onCite={cite} /> : null}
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
