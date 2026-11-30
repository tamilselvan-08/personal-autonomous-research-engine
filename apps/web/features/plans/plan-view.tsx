"use client";

import { AlertTriangle, ChevronDown, Info } from "lucide-react";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import type {
  EstimateRange,
  LimitSource,
  PlanDataField,
  PlanLevel,
  ResearchPlan,
} from "@/types/api";

export const SOURCE_LABELS: Record<string, string> = {
  official_website: "Official websites",
  official_documentation: "Official documentation",
  government_regulatory: "Government & regulatory",
  academic: "Academic publications",
  news: "Reputable news",
  industry_directory: "Industry directories",
  company_filings: "Company filings",
  secondary_aggregator: "Secondary aggregators",
  other: "Other",
};

const LIMIT_LABELS: Record<string, string> = {
  max_target_entities: "Target entities",
  max_subtasks: "Subtasks",
  max_search_queries: "Search queries",
  max_pages_per_entity: "Pages per entity",
  max_depth: "Link depth",
  max_execution_minutes: "Execution time (minutes)",
  max_ai_cost_usd: "AI cost (USD)",
};

const LIMIT_SOURCE: Record<LimitSource["source"], { label: string; tone: "neutral" | "info" | "warning" | "accent" }> = {
  user: { label: "Your limit", tone: "accent" },
  planner: { label: "Planner", tone: "neutral" },
  default: { label: "Default (assumed)", tone: "warning" },
  ceiling: { label: "System maximum", tone: "info" },
  plan_size: { label: "Plan size", tone: "neutral" },
};

const LEVEL_TONE: Record<PlanLevel, "danger" | "warning" | "neutral" | "success"> = {
  high: "danger",
  medium: "warning",
  low: "neutral",
};
const RELIABILITY_TONE: Record<PlanLevel, "success" | "warning" | "danger"> = {
  high: "success",
  medium: "warning",
  low: "danger",
};

export function humanize(name: string): string {
  return name.replace(/_/g, " ");
}

export function formatRange(r: EstimateRange): string {
  const fmt = (n: number) =>
    r.unit === "USD"
      ? `$${n < 1 ? n.toFixed(2) : n.toFixed(n < 100 ? 2 : 0)}`
      : n.toLocaleString("en-US", { maximumFractionDigits: 0 });
  const unit = r.unit === "USD" ? "" : ` ${r.unit}`;
  return r.low === r.high ? `${fmt(r.low)}${unit}` : `${fmt(r.low)}–${fmt(r.high)}${unit}`;
}

/** A collapsible plan section (open by default). */
export function Section({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <details open className="group space-y-3 border-t pt-5 first:border-t-0 first:pt-0">
      <summary className="flex cursor-pointer list-none items-start justify-between gap-2">
        <span className="space-y-0.5">
          <h3 className="text-sm font-semibold">{title}</h3>
          {description ? <span className="block text-[13px] text-muted-foreground">{description}</span> : null}
        </span>
        <ChevronDown
          className="mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-180"
          aria-hidden
        />
      </summary>
      <div className="space-y-3 pt-3">{children}</div>
    </details>
  );
}

function List({ items, empty = "None listed." }: { items: string[]; empty?: string }) {
  if (!items.length) return <p className="text-[13px] text-muted-foreground">{empty}</p>;
  return (
    <ul className="list-disc space-y-1 pl-5 text-[13px] leading-relaxed">
      {items.map((item, i) => (
        <li key={i}>{item}</li>
      ))}
    </ul>
  );
}

function Labeled({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</p>
      <div className="text-[13px]">{children}</div>
    </div>
  );
}

function Chips({ items }: { items: string[] }) {
  if (!items.length) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {items.map((item) => (
        <code key={item} className="rounded bg-muted px-1.5 py-0.5 text-[12px]">
          {item}
        </code>
      ))}
    </span>
  );
}

function FieldsTable({ fields, caption }: { fields: PlanDataField[]; caption: string }) {
  return (
    <div className="overflow-x-auto rounded-md border">
      <Table aria-label={caption}>
        <THead>
          <TR>
            <TH>Field</TH>
            <TH>Description</TH>
            <TH>Type</TH>
            <TH>Required</TH>
            <TH>Verify</TH>
            <TH>Sources</TH>
          </TR>
        </THead>
        <TBody>
          {fields.map((f) => (
            <TR key={f.field_name}>
              <TD className="align-top">
                <code className="text-[12px]">{f.field_name}</code>
                {f.user_requested ? (
                  <Badge tone="accent" className="ml-1.5">
                    Requested
                  </Badge>
                ) : null}
              </TD>
              <TD className="align-top text-[13px]">
                {f.field_description}
                <p className="mt-0.5 text-[12px] text-muted-foreground">{f.extraction_instructions}</p>
              </TD>
              <TD className="align-top text-[13px]">{f.data_type}</TD>
              <TD className="align-top text-[13px]">{f.required ? "Yes" : "No"}</TD>
              <TD className="align-top text-[13px]">{f.verification_required ? "Yes" : "No"}</TD>
              <TD className="align-top text-[12px] text-muted-foreground">
                {f.expected_source_types.map((t) => SOURCE_LABELS[t] ?? humanize(t)).join(", ") || "—"}
              </TD>
            </TR>
          ))}
        </TBody>
      </Table>
    </div>
  );
}

/** Sections A–J of a research plan. Read-only: approval belongs to a later phase. */
export function PlanView({ plan }: { plan: ResearchPlan }) {
  const c = plan.content;
  const scope = c.scope;
  const est = c.estimates;
  return (
    <div className="space-y-5">
      {plan.validation.warnings.length ? (
        <div className="space-y-1.5 rounded-md border border-warning/40 bg-warning/10 p-3" role="note">
          <p className="flex items-center gap-1.5 text-[13px] font-medium">
            <AlertTriangle className="size-3.5" aria-hidden /> Adjusted or assumed by PARE — please review
          </p>
          <List items={plan.validation.warnings} />
        </div>
      ) : null}

      <Section title="Objective summary">
        <p className="text-sm leading-relaxed">{c.objective_summary}</p>
      </Section>

      <Section title="Research scope">
        <div className="grid gap-4 sm:grid-cols-2">
          <Labeled label="Topic">{scope.research_topic}</Labeled>
          <Labeled label="Target">
            {scope.target_entity_count ?? "Not specified"}
            {scope.target_entity_type ? ` × ${scope.target_entity_type}` : ""}
          </Labeled>
          <Labeled label="Geographic scope">{scope.geographic_scope ?? "Not specified"}</Labeled>
          <Labeled label="Time period">{scope.time_period ?? "Not specified"}</Labeled>
          <Labeled label="Include">
            <List items={scope.inclusion_criteria} />
          </Labeled>
          <Labeled label="Exclude">
            <List items={scope.exclusion_criteria} />
          </Labeled>
          <Labeled label="Assumptions">
            <List items={scope.assumptions} />
          </Labeled>
          <Labeled label="Limitations">
            <List items={scope.limitations} />
          </Labeled>
        </div>
      </Section>

      <Section title="Research questions">
        <ol className="space-y-2.5">
          {c.research_questions.map((q) => (
            <li key={q.question_id} className="space-y-0.5">
              <p className="text-sm font-medium">{q.research_question}</p>
              <p className="text-[13px] text-muted-foreground">{q.purpose}</p>
              {q.related_fields.length ? (
                <p className="text-[12px]">
                  <Chips items={q.related_fields} />
                </p>
              ) : null}
            </li>
          ))}
        </ol>
      </Section>

      <Section title="Data fields" description="What will be collected for each entity.">
        <FieldsTable fields={c.data_fields} caption="Data fields" />
        {c.suggested_fields.length ? (
          <div className="space-y-2">
            <p className="text-[13px] text-muted-foreground">
              Suggested by the planner (optional, not part of your requested fields):
            </p>
            <FieldsTable fields={c.suggested_fields} caption="Suggested fields" />
          </div>
        ) : null}
      </Section>

      <Section title="Research subtasks" description="In order; dependencies must finish first.">
        <ol className="space-y-3">
          {c.subtasks.map((s, i) => (
            <li key={s.subtask_id} className="space-y-2 rounded-md border p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[12px] tabular-nums text-muted-foreground">{i + 1}.</span>
                <span className="text-sm font-medium">{s.title}</span>
                <Badge tone={LEVEL_TONE[s.priority]}>{s.priority} priority</Badge>
              </div>
              <p className="text-[13px] leading-relaxed">{s.description}</p>
              <p className="text-[13px] text-muted-foreground">Objective: {s.objective}</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <Labeled label="Search queries">
                  <List items={s.search_queries} empty="None (uses earlier results)." />
                </Labeled>
                <Labeled label="Required fields">
                  <Chips items={s.required_fields} />
                </Labeled>
                <Labeled label="Depends on">
                  {s.dependencies.length
                    ? s.dependencies
                        .map((d) => c.subtasks.find((x) => x.subtask_id === d)?.title ?? d)
                        .join(", ")
                    : "Nothing"}
                </Labeled>
                <Labeled label="Expected output">{s.expected_output}</Labeled>
                {s.target_entities.length ? (
                  <Labeled label="Target entities">
                    <List items={s.target_entities} />
                  </Labeled>
                ) : null}
                {s.source_requirements.length ? (
                  <Labeled label="Source requirements">
                    <List items={s.source_requirements} />
                  </Labeled>
                ) : null}
              </div>
            </li>
          ))}
        </ol>
      </Section>

      <Section
        title="Source strategy"
        description="Kinds of sources to use. No sources have been visited yet."
      >
        <ul className="space-y-2.5">
          {c.source_strategy.categories.map((sc) => (
            <li key={sc.category} className="space-y-0.5">
              <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
                {SOURCE_LABELS[sc.category] ?? humanize(sc.category)}
                <Badge tone={RELIABILITY_TONE[sc.expected_reliability]}>
                  {sc.expected_reliability} reliability
                </Badge>
                {sc.independent_verification_required ? (
                  <Badge tone="neutral">Needs independent confirmation</Badge>
                ) : null}
              </div>
              <p className="text-[13px] text-muted-foreground">
                {sc.why_relevant} Provides: {sc.information_provided}
              </p>
            </li>
          ))}
        </ul>
        {c.source_strategy.notes.length ? <List items={c.source_strategy.notes} /> : null}
      </Section>

      <Section title="Verification strategy" description="Rules a future run will apply. Nothing is verified yet.">
        <div className="grid gap-4 sm:grid-cols-2">
          <Labeled label="Fields to verify">
            <Chips items={c.verification_strategy.fields_requiring_verification} />
          </Labeled>
          <Labeled label="Independent sources required">
            {c.verification_strategy.min_independent_sources}
          </Labeled>
          <Labeled label="Source independence">
            <List items={c.verification_strategy.source_independence_rules} />
          </Labeled>
          <Labeled label="Conflicts">
            <List items={c.verification_strategy.conflict_detection} />
          </Labeled>
          <Labeled label="Missing data">
            <List items={c.verification_strategy.missing_data_handling} />
          </Labeled>
          <Labeled label="Evidence">
            <List items={c.verification_strategy.evidence_requirements} />
          </Labeled>
          <Labeled label="Confidence">
            <List items={c.verification_strategy.confidence_criteria} />
          </Labeled>
        </div>
      </Section>

      <Section title="Research limits" description="A future run stops at the first limit it reaches.">
        <div className="overflow-x-auto rounded-md border">
          <Table aria-label="Research limits">
            <TBody>
              {c.limit_sources.map((ls) => (
                <TR key={ls.limit}>
                  <TD className="text-[13px]">{LIMIT_LABELS[ls.limit] ?? humanize(ls.limit)}</TD>
                  <TD className="text-[13px] tabular-nums">
                    {ls.limit === "max_ai_cost_usd" ? `$${ls.value.toFixed(2)}` : ls.value}
                  </TD>
                  <TD>
                    <Badge tone={LIMIT_SOURCE[ls.source].tone}>{LIMIT_SOURCE[ls.source].label}</Badge>
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
        <Labeled label="Stop conditions">
          <List items={c.limits.stop_conditions} />
        </Labeled>
      </Section>

      <Section
        title="Resource estimates"
        description={
          <span className="inline-flex items-center gap-1.5">
            <Info className="size-3.5" aria-hidden /> Estimated by PARE from the plan&apos;s
            parameters — not measured. Nothing has run.
          </span>
        }
      >
        <div className="grid gap-4 sm:grid-cols-3">
          <Labeled label="Subtasks">{est.subtask_count}</Labeled>
          <Labeled label="Search queries">{est.search_query_count}</Labeled>
          <Labeled label="Target entities">{est.target_entities}</Labeled>
          <Labeled label="Potential sources">{formatRange(est.potential_sources)}</Labeled>
          <Labeled label="Pages to fetch">{formatRange(est.pages_to_fetch)}</Labeled>
          <Labeled label="Extracted values">{formatRange(est.extracted_values)}</Labeled>
          <Labeled label="Duration">{formatRange(est.duration_minutes)}</Labeled>
          <Labeled label="AI cost">
            {est.ai_cost_usd ? formatRange(est.ai_cost_usd) : "Not estimated"}
          </Labeled>
        </div>
        <p className="text-[12px] text-muted-foreground">{est.ai_cost_basis}</p>
        <details className="text-[12px] text-muted-foreground">
          <summary className="cursor-pointer">Assumptions behind these estimates</summary>
          <List items={est.basis} />
        </details>
      </Section>

      <Section title="Risks and recommendations">
        <div className="grid gap-4 sm:grid-cols-2">
          <Labeled label="Research difficulties">
            <List items={c.risks.research_difficulties} />
          </Labeled>
          <Labeled label="Data availability">
            <List items={c.risks.data_availability_risks} />
          </Labeled>
          <Labeled label="Source reliability">
            <List items={c.risks.source_reliability_risks} />
          </Labeled>
          <Labeled label="Ambiguous requirements">
            <List items={c.risks.ambiguous_requirements} />
          </Labeled>
          <Labeled label="Duplication">
            <List items={c.risks.duplication_risks} />
          </Labeled>
          <Labeled label="Scope limitations">
            <List items={c.risks.scope_limitations} />
          </Labeled>
        </div>
        <Labeled label="Recommendations">
          <List items={c.risks.recommendations} />
        </Labeled>
      </Section>
    </div>
  );
}
