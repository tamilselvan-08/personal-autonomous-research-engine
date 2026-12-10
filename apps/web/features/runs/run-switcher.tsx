"use client";

import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { RUN_STATUS_LABELS } from "@/features/runs/labels";
import { api, queryKeys } from "@/lib/api";
import { formatDateTime } from "@/lib/utils";

export const SWITCHER_LIMIT = 50;
const href = (taskId: string, runId: string) => `/research/${taskId}/runs/${runId}`;

/** "Run 3 of 5" with a menu of the task's runs and ‹ › to step between them. */
export function RunSwitcher({ taskId, runId }: { taskId: string; runId: string }) {
  const runs = useQuery({
    queryKey: [...queryKeys.runs(taskId), "switcher"],
    queryFn: () => api.runs.list(taskId, 1, SWITCHER_LIMIT),
  });
  const items = runs.data?.items ?? []; // newest first
  const total = runs.data?.total ?? items.length;
  const index = items.findIndex((r) => r.id === runId);
  if (index < 0 || total < 2) return null;
  const number = (i: number) => total - i;
  const older = items[index + 1];
  const newer = items[index - 1];
  const current = items[index]!;

  return (
    <nav aria-label="Run history" className="flex items-center gap-1">
      <Button variant="outline" size="icon-sm" asChild={!!older} disabled={!older}>
        {older ? (
          <Link href={href(taskId, older.id)} aria-label="Previous run">
            <ChevronLeft />
          </Link>
        ) : (
          <span aria-label="Previous run">
            <ChevronLeft />
          </span>
        )}
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="sm" className="tabular-nums">
            Run {number(index)} of {total} ·{" "}
            {formatDateTime(current.started_at ?? current.created_at)}
            <ChevronDown className="text-muted-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="max-h-80 overflow-y-auto">
          {items.map((r, i) => (
            <DropdownMenuItem key={r.id} asChild>
              <Link
                href={href(taskId, r.id)}
                aria-current={r.id === runId ? "page" : undefined}
                className="flex w-full items-center gap-3 tabular-nums data-[current]:font-medium"
              >
                <span className="w-12 text-muted-foreground">#{number(i)}</span>
                <span className="flex-1">{formatDateTime(r.started_at ?? r.created_at)}</span>
                <span className="text-xs text-muted-foreground">
                  {RUN_STATUS_LABELS[r.status]?.label ?? r.status}
                </span>
              </Link>
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <Button variant="outline" size="icon-sm" asChild={!!newer} disabled={!newer}>
        {newer ? (
          <Link href={href(taskId, newer.id)} aria-label="Next run">
            <ChevronRight />
          </Link>
        ) : (
          <span aria-label="Next run">
            <ChevronRight />
          </span>
        )}
      </Button>
    </nav>
  );
}
