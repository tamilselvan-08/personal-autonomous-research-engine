"use client";

import { Clock, Cpu, Globe, ShieldAlert, SlidersHorizontal } from "lucide-react";
import { useEffect, useState, useRef } from "react";

import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState, Skeleton } from "@/components/ui/misc";
import { TBody, TD, TH, THead, TR, Table } from "@/components/ui/table";
import { useBrowserStatus } from "@/features/browser/hooks";
import { errorMessage } from "@/lib/api-client";
import { useStaggerIn } from "@/lib/motion";
import { cn, formatDateTime } from "@/lib/utils";
import type { BrowserStatus, DomainCooldown, FetchConfig, SourceOutcome } from "@/types/api";

export const WINDOWS = [
  { hours: 24, label: "Last 24 hours" },
  { hours: 168, label: "Last 7 days" },
] as const;

const OUTCOMES: { key: SourceOutcome; label: string }[] = [
  { key: "captured", label: "Captured" },
  { key: "blocked", label: "Blocked" },
  { key: "robots_disallowed", label: "robots.txt" },
  { key: "failed", label: "Failed" },
  { key: "skipped", label: "Skipped" },
  { key: "unsafe_url", label: "Unsafe URL" },
];

const WORKER = {
  online: { label: "Online", tone: "success" },
  offline: { label: "Offline", tone: "warning" },
  unknown: { label: "Unknown", tone: "neutral" },
} as const;

export function formatBytes(n: number): string {
  if (n >= 1_000_000) return `${+(n / 1_000_000).toFixed(1)} MB`;
  if (n >= 1_000) return `${+(n / 1_000).toFixed(1)} kB`;
  return `${n} bytes`;
}

export function formatSeconds(s: number): string {
  if (s >= 3600 && s % 3600 === 0) return `${s / 3600} h`;
  if (s >= 60 && s % 60 === 0) return `${s / 60} min`;
  return `${+s.toFixed(1)} s`;
}

/** Plain-language rows for the read-only fetch settings. */
export function configRows(c: FetchConfig): [string, string][] {
  return [
    ["Wait between requests to one site", formatSeconds(c.fetch_domain_interval_seconds)],
    ["Page load time limit", formatSeconds(c.fetch_timeout_seconds)],
    ["Page size limit", formatBytes(c.fetch_max_bytes)],
    ["Text kept per page", `${c.fetch_max_text_chars.toLocaleString()} characters`],
    ["Search results per query", String(c.search_results_per_query)],
    ["Most pages read per run", String(c.run_max_sources)],
    ["Allowed ports", c.fetch_allowed_ports.join(", ")],
    ["robots.txt kept for", formatSeconds(c.robots_cache_seconds)],
    ["Runs one worker handles at once", String(c.worker_max_jobs)],
    ["Longest a run may take", formatSeconds(c.worker_job_timeout_seconds)],
    ["Attempts per run", String(c.run_max_attempts)],
    ["Cancel noticed within", formatSeconds(c.run_cancel_check_seconds)],
  ];
}

function WorkerCard({ status }: { status: BrowserStatus }) {
  const w = status.worker;
  const tone = WORKER[w.status];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Cpu className="size-4" aria-hidden /> Worker
        </CardTitle>
        <CardDescription>Runs are carried out by a background worker.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={tone.tone}>{tone.label}</Badge>
          <span className="text-muted-foreground">{w.detail}</span>
        </div>
        <dl className="grid grid-cols-2 gap-3">
          <div>
            <dt className="text-xs text-muted-foreground">Last seen</dt>
            <dd>{w.last_seen_at ? formatDateTime(w.last_seen_at) : "—"}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted-foreground">Jobs in progress</dt>
            <dd>{w.jobs_ongoing ?? "—"}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted-foreground">Your queued runs</dt>
            <dd>{status.runs.queued}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted-foreground">Your running runs</dt>
            <dd>{status.runs.running}</dd>
          </div>
        </dl>
        {w.status !== "online" && status.runs.queued > 0 ? (
          <p className="rounded-md bg-warning/10 p-2 text-[13px] text-warning">
            Your queued runs start when a worker is running.
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function ConfigCard({ config }: { config: FetchConfig }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <SlidersHorizontal className="size-4" aria-hidden /> Fetch settings
        </CardTitle>
        <CardDescription>Set by the server administrator; shown read-only.</CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2" aria-label="Fetch settings">
          {configRows(config).map(([label, value]) => (
            <div key={label} className="flex justify-between gap-3 border-b py-1.5 last:border-0">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="text-right font-medium">{value}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-3 text-[13px] text-muted-foreground">
          Pages are read as <code className="rounded bg-muted px-1">{config.fetch_user_agent}</code>
          . PARE obeys robots.txt and never bypasses logins, paywalls or CAPTCHAs.
        </p>
      </CardContent>
    </Card>
  );
}

/** Seconds left, counted down locally from when the status was fetched. */
function useRemaining(cooldown: DomainCooldown, fetchedAt: number): number {
  const deadline = fetchedAt + cooldown.seconds_remaining * 1000;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return Math.max(0, Math.ceil((deadline - now) / 1000));
}

function CooldownRow({ cooldown, fetchedAt }: { cooldown: DomainCooldown; fetchedAt: number }) {
  const left = useRemaining(cooldown, fetchedAt);
  return (
    <li className="flex items-center justify-between gap-3 rounded-md border px-3 py-2 text-sm">
      <span className="font-medium">{cooldown.domain}</span>
      <span className="tabular-nums text-muted-foreground" aria-label={`${cooldown.domain} waits ${left} seconds`}>
        {left > 0 ? `next request in ${left} s` : "ready"}
      </span>
    </li>
  );
}

function CooldownCard({ status, fetchedAt }: { status: BrowserStatus; fetchedAt: number }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Clock className="size-4" aria-hidden /> Site cooldowns
        </CardTitle>
        <CardDescription>
          PARE waits between requests to the same site. Only sites your runs visited are shown.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {status.cooldowns.length ? (
          <ul className="space-y-2" aria-label="Site cooldowns">
            {status.cooldowns.map((c) => (
              <CooldownRow key={`${c.domain}-${c.next_allowed_at}`} cooldown={c} fetchedAt={fetchedAt} />
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">No site is cooling down right now.</p>
        )}
      </CardContent>
    </Card>
  );
}

function RecentCard({
  status,
  windowHours,
  onWindow,
}: {
  status: BrowserStatus;
  windowHours: number;
  onWindow: (hours: number) => void;
}) {
  const { recent } = status;
  const total = Object.values(recent.totals).reduce((a, b) => a + b, 0);
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <Globe className="size-4" aria-hidden /> Recent sources
          </CardTitle>
          <CardDescription>What happened when your runs tried to read pages, by site.</CardDescription>
        </div>
        <div role="radiogroup" aria-label="Time window" className="inline-flex gap-1 rounded-md bg-muted p-1">
          {WINDOWS.map((w) => (
            <button
              key={w.hours}
              type="button"
              role="radio"
              aria-checked={windowHours === w.hours}
              onClick={() => onWindow(w.hours)}
              className={cn(
                "rounded px-3 py-1 text-sm",
                windowHours === w.hours ? "bg-background font-medium shadow-sm" : "text-muted-foreground",
              )}
            >
              {w.label}
            </button>
          ))}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <ul className="flex flex-wrap gap-2" aria-label="Totals">
          {OUTCOMES.map((o) => (
            <li key={o.key}>
              <Badge
                tone={
                  o.key === "captured"
                    ? "success"
                    : (o.key === "blocked" || o.key === "robots_disallowed") && recent.totals[o.key]
                      ? "warning"
                      : "neutral"
                }
              >
                {o.label}: {recent.totals[o.key] ?? 0}
              </Badge>
            </li>
          ))}
        </ul>
        {total === 0 ? (
          <p className="text-sm text-muted-foreground">Your runs haven&apos;t read any pages in this period.</p>
        ) : (
          <div className="overflow-x-auto">
            <Table aria-label="Sources by site">
              <THead>
                <TR>
                  <TH>Site</TH>
                  <TH className="text-right">Total</TH>
                  <TH className="text-right">Captured</TH>
                  <TH className="text-right">Blocked</TH>
                  <TH className="text-right">robots.txt</TH>
                  <TH className="text-right">Failed</TH>
                  <TH>Last read</TH>
                </TR>
              </THead>
              <TBody>
                {recent.domains.map((d) => (
                  <TR key={d.domain}>
                    <TD className="font-medium">{d.domain}</TD>
                    <TD className="text-right tabular-nums">{d.total}</TD>
                    <TD className="text-right tabular-nums">{d.captured}</TD>
                    <TD className={cn("text-right tabular-nums", d.blocked && "font-medium text-warning")}>
                      {d.blocked}
                    </TD>
                    <TD
                      className={cn(
                        "text-right tabular-nums",
                        d.robots_disallowed && "font-medium text-warning",
                      )}
                    >
                      {d.robots_disallowed}
                    </TD>
                    <TD className="text-right tabular-nums">{d.failed + d.skipped + d.unsafe_url}</TD>
                    <TD className="whitespace-nowrap text-muted-foreground">{formatDateTime(d.last_fetched_at)}</TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          </div>
        )}
        {recent.totals.blocked || recent.totals.robots_disallowed ? (
          <p className="flex gap-2 text-[13px] text-muted-foreground">
            <ShieldAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
            Blocked pages (logins, paywalls, CAPTCHAs) and pages robots.txt disallows are recorded
            and skipped, never bypassed.
          </p>
        ) : null}
        {recent.truncated ? (
          <p className="text-[13px] text-muted-foreground">Showing the most recent pages only.</p>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function BrowserStatusView() {
  const [windowHours, setWindowHours] = useState<number>(24);
  const status = useBrowserStatus(windowHours);
  const cards = useRef<HTMLDivElement>(null);
  useStaggerIn(cards, [status.isSuccess], ":scope > .grid > *, :scope > :not(.grid)");

  return (
    <>
      <PageHeader
        title="Browser Manager"
        description="How PARE reads web pages: the worker, fetch limits, site cooldowns and recent results."
      />
      {status.isPending ? (
        <div className="grid gap-6 lg:grid-cols-2">
          <Skeleton className="h-48 w-full" />
          <Skeleton className="h-48 w-full" />
        </div>
      ) : status.isError ? (
        <ErrorState
          title="Couldn't load the browser status"
          message={errorMessage(status.error)}
          onRetry={() => void status.refetch()}
        />
      ) : (
        <div ref={cards} className="space-y-6">
          <div className="grid gap-6 lg:grid-cols-2">
            <WorkerCard status={status.data} />
            <CooldownCard status={status.data} fetchedAt={status.dataUpdatedAt} />
          </div>
          <RecentCard status={status.data} windowHours={windowHours} onWindow={setWindowHours} />
          <ConfigCard config={status.data.config} />
          <p className="text-[13px] text-muted-foreground">
            Not built yet: separate browser profiles and signing in to sites you have access to.
          </p>
        </div>
      )}
    </>
  );
}
