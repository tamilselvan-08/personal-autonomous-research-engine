"use client";

import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { useRunClaims } from "@/features/runs/hooks";
import { claimReason } from "@/features/runs/labels";
import { errorMessage } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import type { ClaimFilter } from "@/types/api";

const FILTERS: { value: ClaimFilter; label: string }[] = [
  { value: "supported", label: "Verified" },
  { value: "unsupported", label: "Unsupported" },
  { value: "all", label: "All" },
];

export function RunClaims({ runId, onCite }: { runId: string; onCite: (id: string) => void }) {
  const [filter, setFilter] = useState<ClaimFilter>("supported");
  const claims = useRunClaims(runId, filter);
  const items = claims.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="space-y-3">
      <div role="radiogroup" aria-label="Show claims" className="inline-flex gap-1 rounded-md bg-muted p-1">
        {FILTERS.map((f) => (
          <button
            key={f.value}
            type="button"
            role="radio"
            aria-checked={filter === f.value}
            onClick={() => setFilter(f.value)}
            className={cn(
              "rounded px-3 py-1 text-sm",
              filter === f.value ? "bg-background font-medium shadow-sm" : "text-muted-foreground",
            )}
          >
            {f.label}
          </button>
        ))}
      </div>
      {claims.isPending ? (
        <Skeleton className="h-32 w-full" />
      ) : claims.isError ? (
        <p className="text-sm text-destructive">{errorMessage(claims.error)}</p>
      ) : !items.length ? (
        <p className="text-sm text-muted-foreground">
          {filter === "supported" ? "No verified values yet." : "No claims here."}
        </p>
      ) : (
        <ul className="space-y-2" aria-label="Claims">
          {items.map((c) => (
            <li key={c.id} className="space-y-1.5 rounded-md border p-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{c.entity_name}</span>
                <code className="rounded bg-muted px-1.5 py-0.5 text-[12px]">{c.field_name}</code>
                <span>= {c.value}</span>
                <Badge tone={c.status === "supported" ? "success" : "warning"} className="ml-auto">
                  {c.status === "supported" ? "Verified" : "Unsupported"}
                </Badge>
              </div>
              <blockquote className="border-l-2 pl-3 text-[13px] text-muted-foreground">
                “{c.quote}”{" "}
                <button
                  type="button"
                  onClick={() => onCite(c.citation_id)}
                  className="rounded bg-accent px-1 font-mono text-[12px] text-accent-foreground hover:bg-primary hover:text-primary-foreground"
                  aria-label={`Show source ${c.citation_id}`}
                >
                  [{c.citation_id}]
                </button>
              </blockquote>
              {c.reason ? <p className="text-[13px] text-warning">{claimReason(c.reason)}</p> : null}
            </li>
          ))}
        </ul>
      )}
      {claims.hasNextPage ? (
        <Button variant="outline" size="sm" disabled={claims.isFetchingNextPage} onClick={() => void claims.fetchNextPage()}>
          {claims.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      ) : null}
    </div>
  );
}
