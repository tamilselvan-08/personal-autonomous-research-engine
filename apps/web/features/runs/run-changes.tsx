"use client";

import { ChevronDown, GitCompareArrows } from "lucide-react";
import Link from "next/link";
import { useRef, useState, type ReactNode } from "react";

import { useRunChanges } from "@/features/runs/hooks";
import { useEnter } from "@/lib/motion";
import { cn, formatDateTime } from "@/lib/utils";
import type { RunChanges, RunDiff } from "@/types/api";

const ID = /\[([SP][1-9][0-9]*)\]/g;
const chip =
  "mx-0.5 rounded bg-accent px-1 align-baseline font-mono text-[0.8em] text-accent-foreground hover:bg-primary hover:text-primary-foreground focus-visible:outline-2 focus-visible:outline-ring";

/** Where a [Pn] id points: the previous run's Sources tab with that source highlighted. */
export function previousSourceHref(taskId: string, previousRunId: string, id: string): string {
  return `/research/${taskId}/runs/${previousRunId}?tab=sources&source=S${id.slice(1)}`;
}

function Ref({
  id,
  changes,
  taskId,
  onCite,
}: {
  id: string;
  changes: RunChanges;
  taskId: string;
  onCite: (id: string) => void;
}) {
  if (id.startsWith("S")) {
    if (!changes.sources[id]) return <span className="font-mono text-[0.8em]">[{id}]</span>;
    return (
      <button
        type="button"
        className={chip}
        aria-label={`Show source ${id}`}
        title={changes.sources[id].title}
        onClick={() => onCite(id)}
      >
        {id}
      </button>
    );
  }
  const prev = changes.previous_sources[id];
  if (!prev) return <span className="font-mono text-[0.8em]">[{id}]</span>;
  return (
    <Link
      className={cn(chip, "inline-block")}
      href={previousSourceHref(taskId, changes.previous_run.id, id)}
      aria-label={`Show source ${id} of the previous run`}
      title={`Previous run · ${prev.title}`}
    >
      {id}
    </Link>
  );
}

/** Plain text with its [Sn] / [Pn] ids turned into chips. Text is never parsed as HTML. */
function Cited({
  text,
  ...rest
}: {
  text: string;
  changes: RunChanges;
  taskId: string;
  onCite: (id: string) => void;
}) {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(ID)) {
    out.push(text.slice(last, m.index));
    out.push(<Ref key={m.index} id={m[1]!} {...rest} />);
    last = (m.index ?? 0) + m[0].length;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}

const COUNT_LABELS: [keyof RunDiff["counts"], (n: number) => string][] = [
  ["new_sources", (n) => `+${n} ${n === 1 ? "source" : "sources"}`],
  ["removed_sources", (n) => `−${n} ${n === 1 ? "source" : "sources"}`],
  ["changed_sources", (n) => `${n} ${n === 1 ? "page" : "pages"} updated`],
  ["new_values", (n) => `${n} new ${n === 1 ? "value" : "values"}`],
  ["changed_values", (n) => `${n} ${n === 1 ? "value" : "values"} changed`],
  ["removed_values", (n) => `${n} ${n === 1 ? "value" : "values"} gone`],
];

function Details({ diff, refs }: { diff: RunDiff; refs: (text: string) => ReactNode }) {
  const groups: [string, string[]][] = [
    [
      "Changed values",
      diff.changed_values.map(
        (v) =>
          `${v.entity} · ${v.field}: ${v.previous_value} [${v.previous_id}] → ${v.value} [${v.id}]`,
      ),
    ],
    ["New values", diff.new_values.map((v) => `${v.entity} · ${v.field}: ${v.value} [${v.id}]`)],
    [
      "Values no longer verified",
      diff.removed_values.map(
        (v) => `${v.entity} · ${v.field}: ${v.previous_value} [${v.previous_id}]`,
      ),
    ],
    ["New sources", diff.new_sources.map((s) => `${s.title} [${s.id}]`)],
    ["Sources no longer found", diff.removed_sources.map((s) => `${s.title} [${s.id}]`)],
    [
      "Pages that changed",
      diff.changed_sources.map((s) => `${s.title} [${s.previous_id}] → [${s.id}]`),
    ],
  ];
  return (
    <div className="space-y-3 text-[13px]">
      {groups
        .filter(([, items]) => items.length)
        .map(([label, items]) => (
          <section key={label} aria-label={label} className="space-y-1">
            <h4 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
              {label}
            </h4>
            <ul className="space-y-0.5">
              {items.map((item, i) => (
                <li key={i} className="break-words">
                  {refs(item)}
                </li>
              ))}
            </ul>
          </section>
        ))}
    </div>
  );
}

/**
 * "Changes since previous run": PARE's own comparison of this run with the task's previous
 * completed run, plus the model's guarded summary of it when there is one. [Sn] opens this
 * run's source; [Pn] opens the previous run's.
 */
export function RunChangesCard({
  runId,
  taskId,
  onCite,
}: {
  runId: string;
  taskId: string;
  onCite: (id: string) => void;
}) {
  const changes = useRunChanges(runId, true);
  const [showAll, setShowAll] = useState(false);
  const [open, setOpen] = useState(true);
  const panel = useRef<HTMLDivElement>(null);
  useEnter(panel, [changes.isSuccess]);
  const c = changes.data;
  if (!c) return null;

  const counts = COUNT_LABELS.filter(([k]) => c.counts[k] > 0);
  const nothing = counts.length === 0;
  const lines = (c.summary_markdown ?? "").split("\n").filter((l) => l.trim());
  const headline = lines[0];
  const bullets = lines.slice(1).map((l) => l.replace(/^- /, ""));
  const refs = (text: string) => <Cited text={text} changes={c} taskId={taskId} onCite={onCite} />;

  return (
    <section
      ref={panel}
      aria-label="Changes since previous run"
      className="glass rounded-xl border p-4 shadow-card"
    >
      <button
        type="button"
        aria-expanded={open}
        aria-controls="run-changes-body"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 text-left text-sm font-semibold"
      >
        <GitCompareArrows className="size-4" aria-hidden />
        <span className="flex-1">
          Changes since previous run
          {c.previous_run.finished_at ? (
            <span className="font-normal text-muted-foreground">
              {" "}
              · {formatDateTime(c.previous_run.finished_at)}
            </span>
          ) : null}
        </span>
        <ChevronDown
          className={cn("size-4 text-muted-foreground transition-transform", open && "rotate-180")}
          aria-hidden
        />
      </button>
      {open ? (
        <div id="run-changes-body" className="mt-3 space-y-3">
          {nothing ? (
            <p className="text-sm text-muted-foreground">
              Nothing changed: the same sources and the same verified values.
            </p>
          ) : (
            <ul aria-label="Change counts" className="flex flex-wrap gap-1.5">
              {counts.map(([k, label]) => (
                <li key={k} className="rounded-full border px-2 py-0.5 text-xs tabular-nums">
                  {label(c.counts[k])}
                </li>
              ))}
            </ul>
          )}
          {headline ? (
            <div className="space-y-1.5 text-sm">
              <p className="font-medium">{refs(headline)}</p>
              {bullets.length ? (
                <ul className="list-disc space-y-1 pl-5">
                  {bullets.map((b, i) => (
                    <li key={i}>{refs(b)}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          {!nothing && headline ? (
            <button
              type="button"
              aria-expanded={showAll}
              onClick={() => setShowAll((s) => !s)}
              className="text-xs text-muted-foreground underline-offset-2 hover:underline"
            >
              {showAll ? "Hide details" : "Show all changes"}
            </button>
          ) : null}
          {!nothing && (showAll || !headline) ? <Details diff={c.diff} refs={refs} /> : null}
        </div>
      ) : null}
    </section>
  );
}
