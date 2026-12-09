"use client";

import { ExternalLink } from "lucide-react";
import { useEffect } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { useRunSources } from "@/features/runs/hooks";
import { SOURCE_STATUS_LABELS } from "@/features/runs/labels";
import { safeHref } from "@/features/runs/report-markdown";
import { errorMessage } from "@/lib/api-client";
import { cn, formatDateTime } from "@/lib/utils";

function host(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

export function sourceAnchor(citationId: string): string {
  return `source-${citationId}`;
}

export function RunSources({ runId, highlight }: { runId: string; highlight: string | null }) {
  const sources = useRunSources(runId);
  const loaded = sources.data?.pages.reduce((n, p) => n + p.items.length, 0) ?? 0;

  // A clicked [Sn] brings its source into view (once that source is loaded).
  useEffect(() => {
    if (!highlight) return;
    const el = document.getElementById(sourceAnchor(highlight));
    el?.scrollIntoView?.({ block: "center", behavior: "smooth" });
    el?.focus({ preventScroll: true });
  }, [highlight, loaded]);

  if (sources.isPending) return <Skeleton className="h-32 w-full" />;
  if (sources.isError) return <p className="text-sm text-destructive">{errorMessage(sources.error)}</p>;
  const items = sources.data.pages.flatMap((p) => p.items);
  if (!items.length) return <p className="text-sm text-muted-foreground">No sources yet.</p>;

  return (
    <div className="space-y-3">
      <ul className="space-y-2" aria-label="Sources">
        {items.map((s) => {
          const url = s.final_url ?? s.url;
          const href = safeHref(url);
          const captured = s.status === "captured";
          return (
            <li
              key={s.id}
              id={s.citation_id ? sourceAnchor(s.citation_id) : undefined}
              data-highlighted={highlight !== null && s.citation_id === highlight}
              tabIndex={-1}
              className={cn(
                "scroll-mt-4 rounded-md border p-3 text-sm outline-none transition-colors",
                highlight !== null && s.citation_id === highlight && "border-primary bg-accent",
                !captured && "opacity-80",
              )}
            >
              <div className="flex flex-wrap items-center gap-2">
                {s.citation_id ? (
                  <span className="font-mono text-[12px] font-semibold">[{s.citation_id}]</span>
                ) : null}
                <span className="min-w-0 flex-1 truncate font-medium">{s.title ?? host(url)}</span>
                <Badge tone={captured ? "success" : s.status === "failed" ? "danger" : "warning"}>
                  {SOURCE_STATUS_LABELS[s.status] ?? s.status}
                </Badge>
              </div>
              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-muted-foreground">
                {href ? (
                  <a
                    href={href}
                    target="_blank"
                    rel="noopener noreferrer nofollow"
                    className="inline-flex min-w-0 items-center gap-1 truncate text-primary hover:underline"
                  >
                    {host(url)} <ExternalLink className="size-3" aria-hidden />
                  </a>
                ) : (
                  <span>{host(url)}</span>
                )}
                <span>{formatDateTime(s.fetched_at)}</span>
                {s.reason ? <span>{s.reason}</span> : null}
              </div>
            </li>
          );
        })}
      </ul>
      {sources.hasNextPage ? (
        <Button variant="outline" size="sm" disabled={sources.isFetchingNextPage} onClick={() => void sources.fetchNextPage()}>
          {sources.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </div>
  );
}
