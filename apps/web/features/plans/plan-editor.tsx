"use client";

import { ArrowDown, ArrowUp, Lock, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { SOURCE_LABELS, humanize } from "@/features/plans/plan-view";
import type {
  EditableField,
  PlanEdit,
  PlanLevel,
  PlanSubtask,
  ResearchPlanContent,
  ResearchQuestion,
  SourceCategory,
  TaskHints,
} from "@/types/api";

export const DATA_TYPES = [
  "string",
  "text",
  "integer",
  "number",
  "money",
  "percent",
  "date",
  "url",
  "email",
  "boolean",
  "enum",
  "list[string]",
  "list[person_name]",
] as const;
export const SOURCE_CATEGORIES = Object.keys(SOURCE_LABELS);
const LEVELS: PlanLevel[] = ["high", "medium", "low"];

const LIMIT_FIELDS: { key: keyof Omit<PlanEdit["limits"], "stop_conditions">; label: string; step?: string }[] = [
  { key: "max_target_entities", label: "Target entities" },
  { key: "max_subtasks", label: "Subtasks" },
  { key: "max_search_queries", label: "Search queries" },
  { key: "max_pages_per_entity", label: "Pages per entity" },
  { key: "max_depth", label: "Link depth" },
  { key: "max_execution_minutes", label: "Execution time (minutes)" },
  { key: "max_ai_cost_usd", label: "AI cost (USD)", step: "0.01" },
];

const RISK_FIELDS: { key: keyof PlanEdit["risks"]; label: string }[] = [
  { key: "research_difficulties", label: "Research difficulties" },
  { key: "data_availability_risks", label: "Data availability" },
  { key: "source_reliability_risks", label: "Source reliability" },
  { key: "ambiguous_requirements", label: "Ambiguous requirements" },
  { key: "duplication_risks", label: "Duplication" },
  { key: "scope_limitations", label: "Scope limitations" },
  { key: "recommendations", label: "Recommendations" },
];

/** The stored plan in the shape the editor sends (derived parts removed). */
export function toPlanEdit(content: ResearchPlanContent): PlanEdit {
  const strip = ({ user_requested: _ignored, ...f }: ResearchPlanContent["data_fields"][number]): EditableField => f;
  const copy: ResearchPlanContent = JSON.parse(JSON.stringify(content));
  return {
    title: copy.title,
    objective_summary: copy.objective_summary,
    scope: copy.scope,
    research_questions: copy.research_questions,
    data_fields: copy.data_fields.map(strip),
    suggested_fields: copy.suggested_fields.map(strip),
    subtasks: copy.subtasks,
    source_strategy: copy.source_strategy,
    verification_strategy: copy.verification_strategy,
    limits: copy.limits,
    risks: copy.risks,
  };
}

export const toLines = (items: string[]) => items.join("\n");
export const fromLines = (text: string) =>
  text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);
export const fromCsv = (text: string) =>
  text
    .split(",")
    .map((l) => l.trim())
    .filter(Boolean);

function nextId(prefix: string, used: string[]): string {
  let n = used.length + 1;
  while (used.includes(`${prefix}${n}`)) n += 1;
  return `${prefix}${n}`;
}

function move<T>(items: T[], from: number, to: number): T[] {
  if (to < 0 || to >= items.length) return items;
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item as T);
  return next;
}

// --- small inputs ----------------------------------------------------------------------

function Text({ id, label, value, onChange, hint, disabled }: { id: string; label: string; value: string; onChange: (v: string) => void; hint?: string; disabled?: boolean }) {
  return (
    <Field id={id} label={label} hint={hint}>
      <Input id={id} value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} />
    </Field>
  );
}

function Area({ id, label, value, onChange, rows = 3, hint }: { id: string; label: string; value: string; onChange: (v: string) => void; rows?: number; hint?: string }) {
  return (
    <Field id={id} label={label} hint={hint}>
      <Textarea id={id} rows={rows} value={value} onChange={(e) => onChange(e.target.value)} />
    </Field>
  );
}

/** A list of strings edited as one item per line. Keeps raw text while typing. */
function Lines({ id, label, items, onChange, hint, rows = 3 }: { id: string; label: string; items: string[]; onChange: (v: string[]) => void; hint?: string; rows?: number }) {
  const [text, setText] = useState(toLines(items));
  return (
    <Field id={id} label={label} hint={hint ?? "One per line."}>
      <Textarea
        id={id}
        rows={rows}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          onChange(fromLines(e.target.value));
        }}
      />
    </Field>
  );
}

/** Field names edited as a comma-separated list. */
function Csv({ id, label, items, onChange, hint }: { id: string; label: string; items: string[]; onChange: (v: string[]) => void; hint?: string }) {
  const [text, setText] = useState(items.join(", "));
  return (
    <Field id={id} label={label} hint={hint ?? "Field names, separated by commas."}>
      <Input
        id={id}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          onChange(fromCsv(e.target.value));
        }}
      />
    </Field>
  );
}

function NumberInput({ id, label, value, onChange, step, disabled, hint }: { id: string; label: string; value: number | null; onChange: (v: number | null) => void; step?: string; disabled?: boolean; hint?: string }) {
  return (
    <Field id={id} label={label} hint={hint}>
      <Input
        id={id}
        type="number"
        step={step ?? "1"}
        min={0}
        value={value ?? ""}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
      />
    </Field>
  );
}

function Check({ id, label, checked, onChange, disabled }: { id: string; label: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label htmlFor={id} className="flex items-center gap-2 text-[13px]">
      <input id={id} type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

function Group({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <fieldset className="space-y-4 border-t pt-5 first:border-t-0 first:pt-0">
      <legend className="text-sm font-semibold">{title}</legend>
      {description ? <p className="-mt-2 text-[13px] text-muted-foreground">{description}</p> : null}
      {children}
    </fieldset>
  );
}

function ItemCard({ label, onRemove, onUp, onDown, locked, children }: { label: string; onRemove?: () => void; onUp?: () => void; onDown?: () => void; locked?: string; children: ReactNode }) {
  return (
    <div className="space-y-3 rounded-md border p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-[13px] font-medium">
          {label}
          {locked ? (
            <Badge tone="accent" title={locked}>
              <Lock className="size-3" aria-hidden /> Required by task
            </Badge>
          ) : null}
        </span>
        <span className="flex gap-1">
          {onUp ? (
            <Button type="button" size="icon-sm" variant="ghost" aria-label={`Move ${label} up`} onClick={onUp}>
              <ArrowUp />
            </Button>
          ) : null}
          {onDown ? (
            <Button type="button" size="icon-sm" variant="ghost" aria-label={`Move ${label} down`} onClick={onDown}>
              <ArrowDown />
            </Button>
          ) : null}
          {onRemove ? (
            <Button type="button" size="icon-sm" variant="ghost" aria-label={`Remove ${label}`} onClick={onRemove} disabled={!!locked}>
              <Trash2 />
            </Button>
          ) : null}
        </span>
      </div>
      {children}
    </div>
  );
}

// --- section editors -------------------------------------------------------------------

function FieldEditor({ field, index, prefix, requested, onChange }: { field: EditableField; index: number; prefix: string; requested: boolean; onChange: (f: EditableField) => void }) {
  const id = `${prefix}-${index}`;
  const set = <K extends keyof EditableField>(key: K, value: EditableField[K]) => onChange({ ...field, [key]: value });
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Text id={`${id}-name`} label="Field name" value={field.field_name} onChange={(v) => set("field_name", v)} disabled={requested} hint="lowercase_with_underscores" />
      <Field id={`${id}-type`} label="Data type">
        <NativeSelect id={`${id}-type`} value={field.data_type} onChange={(e) => set("data_type", e.target.value)}>
          {DATA_TYPES.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </NativeSelect>
      </Field>
      <Text id={`${id}-desc`} label="Description" value={field.field_description} onChange={(v) => set("field_description", v)} />
      <Text id={`${id}-instr`} label="Extraction instructions" value={field.extraction_instructions} onChange={(v) => set("extraction_instructions", v)} />
      <div className="flex flex-wrap gap-4 sm:col-span-2">
        <Check id={`${id}-req`} label="Required" checked={field.required} onChange={(v) => set("required", v)} disabled={requested} />
        <Check id={`${id}-ver`} label="Needs verification" checked={field.verification_required} onChange={(v) => set("verification_required", v)} />
      </div>
      <div className="space-y-1.5 sm:col-span-2">
        <p className="text-[13px] font-medium">Expected sources</p>
        <div className="flex flex-wrap gap-x-4 gap-y-1.5">
          {SOURCE_CATEGORIES.map((c) => (
            <Check
              key={c}
              id={`${id}-src-${c}`}
              label={SOURCE_LABELS[c] ?? humanize(c)}
              checked={field.expected_source_types.includes(c)}
              onChange={(on) =>
                set(
                  "expected_source_types",
                  on ? [...field.expected_source_types, c] : field.expected_source_types.filter((x) => x !== c),
                )
              }
            />
          ))}
        </div>
      </div>
    </div>
  );
}

const newField = (name: string): EditableField => ({
  field_name: name,
  field_description: "",
  data_type: "string",
  required: false,
  verification_required: false,
  expected_source_types: [],
  extraction_instructions: "",
});

function SubtaskEditor({ subtask, index, all, onChange }: { subtask: PlanSubtask; index: number; all: PlanSubtask[]; onChange: (s: PlanSubtask) => void }) {
  const id = `subtask-${index}`;
  const set = <K extends keyof PlanSubtask>(key: K, value: PlanSubtask[K]) => onChange({ ...subtask, [key]: value });
  const others = all.filter((s) => s.subtask_id !== subtask.subtask_id);
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Text id={`${id}-title`} label="Title" value={subtask.title} onChange={(v) => set("title", v)} />
      <Field id={`${id}-priority`} label="Priority">
        <NativeSelect id={`${id}-priority`} value={subtask.priority} onChange={(e) => set("priority", e.target.value as PlanLevel)}>
          {LEVELS.map((l) => (
            <option key={l} value={l}>
              {l}
            </option>
          ))}
        </NativeSelect>
      </Field>
      <div className="sm:col-span-2">
        <Area id={`${id}-desc`} label="Description" value={subtask.description} onChange={(v) => set("description", v)} rows={2} />
      </div>
      <Text id={`${id}-obj`} label="Objective" value={subtask.objective} onChange={(v) => set("objective", v)} />
      <Text id={`${id}-out`} label="Expected output" value={subtask.expected_output} onChange={(v) => set("expected_output", v)} />
      <Lines id={`${id}-queries`} label="Search queries" items={subtask.search_queries} onChange={(v) => set("search_queries", v)} />
      <Lines id={`${id}-entities`} label="Target entities" items={subtask.target_entities} onChange={(v) => set("target_entities", v)} />
      <Csv id={`${id}-fields`} label="Required fields" items={subtask.required_fields} onChange={(v) => set("required_fields", v)} />
      <Lines id={`${id}-sources`} label="Source requirements" items={subtask.source_requirements} onChange={(v) => set("source_requirements", v)} />
      {others.length ? (
        <div className="space-y-1.5 sm:col-span-2">
          <p className="text-[13px] font-medium">Depends on</p>
          <div className="flex flex-wrap gap-x-4 gap-y-1.5">
            {others.map((o) => (
              <Check
                key={o.subtask_id}
                id={`${id}-dep-${o.subtask_id}`}
                label={o.title || o.subtask_id}
                checked={subtask.dependencies.includes(o.subtask_id)}
                onChange={(on) =>
                  set("dependencies", on ? [...subtask.dependencies, o.subtask_id] : subtask.dependencies.filter((d) => d !== o.subtask_id))
                }
              />
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}

// --- the editor ------------------------------------------------------------------------

export interface PlanEditorProps {
  initial: ResearchPlanContent;
  hints: TaskHints;
  pending: boolean;
  problems: string[];
  onSave: (plan: PlanEdit, changeSummary: string) => void;
  onCancel: () => void;
}

export function PlanEditor({ initial, hints, pending, problems, onSave, onCancel }: PlanEditorProps) {
  const [plan, setPlan] = useState<PlanEdit>(() => toPlanEdit(initial));
  const [summary, setSummary] = useState("");
  const requested = new Set(hints.required_fields);
  const update = <K extends keyof PlanEdit>(key: K, value: PlanEdit[K]) => setPlan((p) => ({ ...p, [key]: value }));
  const scope = <K extends keyof PlanEdit["scope"]>(key: K, value: PlanEdit["scope"][K]) => update("scope", { ...plan.scope, [key]: value });
  const verify = <K extends keyof PlanEdit["verification_strategy"]>(key: K, value: PlanEdit["verification_strategy"][K]) =>
    update("verification_strategy", { ...plan.verification_strategy, [key]: value });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!pending) onSave(plan, summary.trim());
  }

  return (
    <form onSubmit={submit} className="space-y-6" aria-label="Edit research plan">
      <p className="rounded-md border bg-muted/40 p-3 text-[13px]">
        Saving creates a <strong>new version</strong>. The version you are editing stays unchanged.
        Fields marked <em>Required by task</em> come from the task&apos;s planning hints and can&apos;t be removed.
      </p>

      {problems.length ? (
        <div role="alert" className="space-y-1.5 rounded-md border border-destructive/30 bg-destructive/10 p-3 text-[13px]">
          <p className="font-medium text-destructive">The plan can&apos;t be saved yet:</p>
          <ul className="list-disc space-y-0.5 pl-5">
            {problems.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <Group title="Overview">
        <Text id="edit-title" label="Research title" value={plan.title} onChange={(v) => update("title", v)} />
        <Area id="edit-summary" label="Objective summary" value={plan.objective_summary} onChange={(v) => update("objective_summary", v)} />
      </Group>

      <Group title="Research scope">
        <div className="grid gap-4 sm:grid-cols-2">
          <Text id="edit-topic" label="Research topic" value={plan.scope.research_topic} onChange={(v) => scope("research_topic", v)} />
          <Text id="edit-entity-type" label="Entity type" value={plan.scope.target_entity_type ?? ""} onChange={(v) => scope("target_entity_type", v || null)} />
          <Text id="edit-geo" label="Geographic scope" value={plan.scope.geographic_scope ?? ""} onChange={(v) => scope("geographic_scope", v || null)} />
          <Text id="edit-period" label="Time period" value={plan.scope.time_period ?? ""} onChange={(v) => scope("time_period", v || null)} />
          <NumberInput
            id="edit-target"
            label="Target count"
            value={plan.scope.target_entity_count}
            onChange={(v) => scope("target_entity_count", v)}
            disabled={hints.target_count != null}
            hint={hints.target_count != null ? "Set in the task's planning hints." : undefined}
          />
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <Lines id="edit-include" label="Inclusion criteria" items={plan.scope.inclusion_criteria} onChange={(v) => scope("inclusion_criteria", v)} />
          <Lines id="edit-exclude" label="Exclusion criteria" items={plan.scope.exclusion_criteria} onChange={(v) => scope("exclusion_criteria", v)} />
          <Lines id="edit-assumptions" label="Assumptions" items={plan.scope.assumptions} onChange={(v) => scope("assumptions", v)} />
          <Lines id="edit-limitations" label="Limitations" items={plan.scope.limitations} onChange={(v) => scope("limitations", v)} />
        </div>
      </Group>

      <Group title="Research questions">
        {plan.research_questions.map((q, i) => {
          const setQ = (next: ResearchQuestion) =>
            update("research_questions", plan.research_questions.map((x, j) => (j === i ? next : x)));
          return (
            <ItemCard
              key={q.question_id}
              label={`Question ${i + 1}`}
              onRemove={plan.research_questions.length > 1 ? () => update("research_questions", plan.research_questions.filter((_, j) => j !== i)) : undefined}
            >
              <Text id={`q-${i}-text`} label="Question" value={q.research_question} onChange={(v) => setQ({ ...q, research_question: v })} />
              <div className="grid gap-3 sm:grid-cols-2">
                <Text id={`q-${i}-purpose`} label="Purpose" value={q.purpose} onChange={(v) => setQ({ ...q, purpose: v })} />
                <Csv id={`q-${i}-fields`} label="Related fields" items={q.related_fields} onChange={(v) => setQ({ ...q, related_fields: v })} />
              </div>
            </ItemCard>
          );
        })}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            update("research_questions", [
              ...plan.research_questions,
              { question_id: nextId("q", plan.research_questions.map((q) => q.question_id)), research_question: "", purpose: "", related_fields: [] },
            ])
          }
        >
          <Plus /> Add question
        </Button>
      </Group>

      <Group title="Extraction fields" description="What will be collected for each entity.">
        {plan.data_fields.map((f, i) => (
          <ItemCard
            key={i}
            label={f.field_name || `Field ${i + 1}`}
            locked={requested.has(f.field_name) ? "This field is required by the task's planning hints." : undefined}
            onRemove={() => update("data_fields", plan.data_fields.filter((_, j) => j !== i))}
          >
            <FieldEditor
              field={f}
              index={i}
              prefix="field"
              requested={requested.has(f.field_name)}
              onChange={(next) => update("data_fields", plan.data_fields.map((x, j) => (j === i ? next : x)))}
            />
          </ItemCard>
        ))}
        <Button type="button" variant="outline" size="sm" onClick={() => update("data_fields", [...plan.data_fields, newField("")])}>
          <Plus /> Add field
        </Button>
        {plan.suggested_fields.length ? (
          <div className="space-y-3">
            <p className="text-[13px] text-muted-foreground">Suggested fields (optional):</p>
            {plan.suggested_fields.map((f, i) => (
              <ItemCard key={`s-${i}`} label={f.field_name || `Suggestion ${i + 1}`} onRemove={() => update("suggested_fields", plan.suggested_fields.filter((_, j) => j !== i))}>
                <FieldEditor field={f} index={i} prefix="suggested" requested={false} onChange={(next) => update("suggested_fields", plan.suggested_fields.map((x, j) => (j === i ? next : x)))} />
              </ItemCard>
            ))}
          </div>
        ) : null}
      </Group>

      <Group title="Research subtasks" description="In order; a subtask may depend only on others in this list.">
        {plan.subtasks.map((s, i) => (
          <ItemCard
            key={s.subtask_id}
            label={s.title || `Subtask ${i + 1}`}
            onUp={i > 0 ? () => update("subtasks", move(plan.subtasks, i, i - 1)) : undefined}
            onDown={i < plan.subtasks.length - 1 ? () => update("subtasks", move(plan.subtasks, i, i + 1)) : undefined}
            onRemove={
              plan.subtasks.length > 1
                ? () =>
                    update(
                      "subtasks",
                      plan.subtasks
                        .filter((_, j) => j !== i)
                        .map((x) => ({ ...x, dependencies: x.dependencies.filter((d) => d !== s.subtask_id) })),
                    )
                : undefined
            }
          >
            <SubtaskEditor subtask={s} index={i} all={plan.subtasks} onChange={(next) => update("subtasks", plan.subtasks.map((x, j) => (j === i ? next : x)))} />
          </ItemCard>
        ))}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            update("subtasks", [
              ...plan.subtasks,
              {
                subtask_id: nextId("s", plan.subtasks.map((s) => s.subtask_id)),
                title: "",
                description: "",
                objective: "",
                search_queries: [],
                target_entities: [],
                required_fields: [],
                expected_output: "",
                source_requirements: [],
                dependencies: [],
                priority: "medium",
              },
            ])
          }
        >
          <Plus /> Add subtask
        </Button>
      </Group>

      <Group title="Source strategy">
        {plan.source_strategy.categories.map((c, i) => {
          const setC = (next: SourceCategory) =>
            update("source_strategy", { ...plan.source_strategy, categories: plan.source_strategy.categories.map((x, j) => (j === i ? next : x)) });
          return (
            <ItemCard
              key={i}
              label={SOURCE_LABELS[c.category] ?? humanize(c.category)}
              onRemove={plan.source_strategy.categories.length > 1 ? () => update("source_strategy", { ...plan.source_strategy, categories: plan.source_strategy.categories.filter((_, j) => j !== i) }) : undefined}
            >
              <div className="grid gap-3 sm:grid-cols-2">
                <Field id={`src-${i}-cat`} label="Category">
                  <NativeSelect id={`src-${i}-cat`} value={c.category} onChange={(e) => setC({ ...c, category: e.target.value })}>
                    {SOURCE_CATEGORIES.map((x) => (
                      <option key={x} value={x}>
                        {SOURCE_LABELS[x]}
                      </option>
                    ))}
                  </NativeSelect>
                </Field>
                <Field id={`src-${i}-rel`} label="Expected reliability">
                  <NativeSelect id={`src-${i}-rel`} value={c.expected_reliability} onChange={(e) => setC({ ...c, expected_reliability: e.target.value as PlanLevel })}>
                    {LEVELS.map((l) => (
                      <option key={l} value={l}>
                        {l}
                      </option>
                    ))}
                  </NativeSelect>
                </Field>
                <Text id={`src-${i}-why`} label="Why relevant" value={c.why_relevant} onChange={(v) => setC({ ...c, why_relevant: v })} />
                <Text id={`src-${i}-info`} label="Information provided" value={c.information_provided} onChange={(v) => setC({ ...c, information_provided: v })} />
                <Check id={`src-${i}-ind`} label="Needs independent confirmation" checked={c.independent_verification_required} onChange={(v) => setC({ ...c, independent_verification_required: v })} />
              </div>
            </ItemCard>
          );
        })}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            update("source_strategy", {
              ...plan.source_strategy,
              categories: [
                ...plan.source_strategy.categories,
                { category: "other", why_relevant: "", information_provided: "", expected_reliability: "medium", independent_verification_required: true },
              ],
            })
          }
        >
          <Plus /> Add source category
        </Button>
        <Lines id="src-notes" label="Notes" items={plan.source_strategy.notes} onChange={(v) => update("source_strategy", { ...plan.source_strategy, notes: v })} />
      </Group>

      <Group title="Verification strategy">
        <div className="grid gap-4 sm:grid-cols-2">
          <Csv id="ver-fields" label="Fields to verify" items={plan.verification_strategy.fields_requiring_verification} onChange={(v) => verify("fields_requiring_verification", v)} />
          <NumberInput id="ver-min" label="Independent sources required" value={plan.verification_strategy.min_independent_sources} onChange={(v) => verify("min_independent_sources", v ?? 0)} />
          <Lines id="ver-independence" label="Source independence rules" items={plan.verification_strategy.source_independence_rules} onChange={(v) => verify("source_independence_rules", v)} />
          <Lines id="ver-conflicts" label="Conflict detection" items={plan.verification_strategy.conflict_detection} onChange={(v) => verify("conflict_detection", v)} />
          <Lines id="ver-missing" label="Missing data handling" items={plan.verification_strategy.missing_data_handling} onChange={(v) => verify("missing_data_handling", v)} />
          <Lines id="ver-evidence" label="Evidence requirements" items={plan.verification_strategy.evidence_requirements} onChange={(v) => verify("evidence_requirements", v)} />
          <Lines id="ver-confidence" label="Confidence criteria" items={plan.verification_strategy.confidence_criteria} onChange={(v) => verify("confidence_criteria", v)} />
        </div>
      </Group>

      <Group title="Research limits" description="A future run stops at the first limit it reaches. Limits can't exceed the task's hard limits or the system maximum.">
        <div className="grid gap-4 sm:grid-cols-3">
          {LIMIT_FIELDS.map((l) => (
            <NumberInput
              key={l.key}
              id={`limit-${l.key}`}
              label={l.label}
              step={l.step}
              value={plan.limits[l.key]}
              onChange={(v) => update("limits", { ...plan.limits, [l.key]: v ?? 0 })}
            />
          ))}
        </div>
        <Lines id="limit-stops" label="Stop conditions" items={plan.limits.stop_conditions} onChange={(v) => update("limits", { ...plan.limits, stop_conditions: v })} />
      </Group>

      <Group title="Risks and recommendations">
        <div className="grid gap-4 sm:grid-cols-2">
          {RISK_FIELDS.map((r) => (
            <Lines key={r.key} id={`risk-${r.key}`} label={r.label} items={plan.risks[r.key]} onChange={(v) => update("risks", { ...plan.risks, [r.key]: v })} rows={2} />
          ))}
        </div>
      </Group>

      <div className="space-y-3 border-t pt-5">
        <Field id="edit-change-summary" label="What did you change?" hint="Optional; shown in the review history.">
          <Input id="edit-change-summary" value={summary} maxLength={500} onChange={(e) => setSummary(e.target.value)} />
        </Field>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={pending}>
            {pending ? "Saving…" : "Save as new version"}
          </Button>
          <Button type="button" variant="outline" onClick={onCancel} disabled={pending}>
            Cancel
          </Button>
        </div>
      </div>
    </form>
  );
}
