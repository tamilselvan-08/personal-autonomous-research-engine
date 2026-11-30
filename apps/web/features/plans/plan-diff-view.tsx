"use client";

import { Badge } from "@/components/ui/badge";
import { humanize } from "@/features/plans/plan-view";
import type { FieldChange, ListDiff, PlanDiff } from "@/types/api";

export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.length ? value.map(formatValue).join("; ") : "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function Change({ change }: { change: FieldChange }) {
  return (
    <li className="space-y-0.5 text-[13px]">
      <span className="font-medium">{humanize(change.field)}</span>
      <div className="grid gap-1 sm:grid-cols-2">
        <p className="rounded bg-destructive/10 px-2 py-1 line-through decoration-destructive/50" aria-label="Before">
          {formatValue(change.before)}
        </p>
        <p className="rounded bg-success/10 px-2 py-1" aria-label="After">
          {formatValue(change.after)}
        </p>
      </div>
    </li>
  );
}

function Changes({ changes }: { changes: FieldChange[] }) {
  return (
    <ul className="space-y-2">
      {changes.map((c) => (
        <Change key={c.field} change={c} />
      ))}
    </ul>
  );
}

function ListSection({ title, diff }: { title: string; diff: ListDiff }) {
  if (!diff.added.length && !diff.removed.length && !diff.changed.length) return null;
  return (
    <section className="space-y-2" aria-label={title}>
      <h4 className="text-sm font-semibold">{title}</h4>
      <div className="flex flex-wrap gap-1.5">
        {diff.added.map((k) => (
          <Badge key={`a-${k}`} tone="success">
            + {k}
          </Badge>
        ))}
        {diff.removed.map((k) => (
          <Badge key={`r-${k}`} tone="danger">
            − {k}
          </Badge>
        ))}
      </div>
      {diff.changed.map((item) => (
        <div key={item.key} className="space-y-1.5 rounded-md border p-2.5">
          <p className="text-[13px]">
            Changed <code className="rounded bg-muted px-1">{item.key}</code>
          </p>
          <Changes changes={item.changes} />
        </div>
      ))}
    </section>
  );
}

function ObjectSection({ title, changes }: { title: string; changes: FieldChange[] }) {
  if (!changes.length) return null;
  return (
    <section className="space-y-2" aria-label={title}>
      <h4 className="text-sm font-semibold">{title}</h4>
      <Changes changes={changes} />
    </section>
  );
}

/** Differences from version `fromVersion` to version `toVersion`. */
export function PlanDiffView({ diff, fromVersion, toVersion }: { diff: PlanDiff; fromVersion: number; toVersion: number }) {
  if (diff.identical) {
    return <p className="text-sm text-muted-foreground">Versions {fromVersion} and {toVersion} have the same content.</p>;
  }
  return (
    <div className="space-y-5">
      <p className="text-[13px] text-muted-foreground">
        Changes from version {fromVersion} to version {toVersion}.{" "}
        <span className="text-destructive">Before</span> / <span className="text-success">after</span>.
      </p>
      <ObjectSection title="Title and summary" changes={diff.scalars} />
      <ListSection title="Extraction fields" diff={diff.data_fields} />
      <ListSection title="Suggested fields" diff={diff.suggested_fields} />
      <ListSection title="Research questions" diff={diff.research_questions} />
      <ListSection title="Subtasks" diff={diff.subtasks} />
      <ObjectSection title="Research limits" changes={diff.limits} />
      <ObjectSection title="Verification strategy" changes={diff.verification_strategy} />
      <ListSection title="Source categories" diff={diff.source_categories} />
      <ObjectSection title="Research scope" changes={diff.scope} />
      <ObjectSection title="Risks and recommendations" changes={diff.risks} />
    </div>
  );
}
