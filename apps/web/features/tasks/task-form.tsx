"use client";

import { ChevronDown } from "lucide-react";
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { useProjectOptions } from "@/features/projects/hooks";
import {
  EMPTY_HINTS,
  TASK_LIMITS,
  toTaskInput,
  validateTaskForm,
  type HintFormValues,
  type TaskFormErrors,
  type TaskFormValues,
} from "@/features/tasks/validation";
import { ApiError, errorMessage } from "@/lib/api-client";
import type { TaskInput } from "@/types/api";

interface TaskFormProps {
  initial?: Partial<TaskFormValues>;
  submitLabel: string;
  onSubmit: (input: TaskInput) => Promise<unknown>;
  onCancel?: () => void;
}

export function TaskForm({ initial, submitLabel, onSubmit, onCancel }: TaskFormProps) {
  const projects = useProjectOptions();
  const [values, setValues] = useState<TaskFormValues>({
    title: initial?.title ?? "",
    objective: initial?.objective ?? "",
    description: initial?.description ?? "",
    projectId: initial?.projectId ?? "",
    hints: initial?.hints ?? { ...EMPTY_HINTS },
  });
  const hints = values.hints ?? EMPTY_HINTS;
  const hasHints = Object.values(initial?.hints ?? EMPTY_HINTS).some((v) => v.trim());
  const setHint = (key: keyof HintFormValues) => (value: string) =>
    setValues((v) => ({ ...v, hints: { ...(v.hints ?? EMPTY_HINTS), [key]: value } }));
  const [errors, setErrors] = useState<TaskFormErrors & { project_id?: string }>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const set = (key: Exclude<keyof TaskFormValues, "hints">) => (value: string) =>
    setValues((v) => ({ ...v, [key]: value }));

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    const clientErrors = validateTaskForm(values);
    setErrors(clientErrors);
    if (Object.keys(clientErrors).length) return;
    setPending(true);
    try {
      await onSubmit(toTaskInput(values));
    } catch (error) {
      if (error instanceof ApiError && error.fieldErrors.length) setErrors(error.fieldMessages());
      else setFormError(errorMessage(error));
    } finally {
      setPending(false);
    }
  }

  const objectiveLength = values.objective.trim().length;

  return (
    <form onSubmit={handleSubmit} noValidate className="space-y-5">
      <Field id="title" label="Title" error={errors.title} required>
        <Input
          id="title"
          value={values.title}
          onChange={(e) => set("title")(e.target.value)}
          placeholder="e.g. AI startups in India"
          maxLength={TASK_LIMITS.titleMax}
          aria-invalid={!!errors.title}
          aria-describedby={errors.title ? "title-error" : undefined}
          autoFocus
        />
      </Field>

      <Field
        id="objective"
        label="Research objective"
        error={errors.objective}
        hint={
          <span className="flex justify-between gap-4">
            <span>Describe what to find, which fields to collect, and how to verify them.</span>
            <span className="tabular-nums">
              {objectiveLength}/{TASK_LIMITS.objectiveMax}
            </span>
          </span>
        }
        required
      >
        <Textarea
          id="objective"
          rows={6}
          value={values.objective}
          onChange={(e) => set("objective")(e.target.value)}
          placeholder="Research the top 50 AI startups in India. Collect company name, website, founders, funding, products, headquarters and official LinkedIn page. Verify key facts using at least two sources."
          aria-invalid={!!errors.objective}
          aria-describedby={errors.objective ? "objective-error" : "objective-hint"}
        />
      </Field>

      <Field
        id="description"
        label="Notes"
        error={errors.description}
        hint="Optional. Context for yourself, such as who the research is for."
      >
        <Textarea
          id="description"
          rows={3}
          value={values.description}
          onChange={(e) => set("description")(e.target.value)}
          aria-invalid={!!errors.description}
        />
      </Field>

      <Field
        id="project"
        label="Project"
        error={errors.project_id}
        hint={projects.isError ? "Projects could not be loaded." : "Optional."}
      >
        <NativeSelect
          id="project"
          value={values.projectId}
          onChange={(e) => set("projectId")(e.target.value)}
          disabled={projects.isPending}
          aria-invalid={!!errors.project_id}
        >
          <option value="">No project</option>
          {projects.data?.items.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </NativeSelect>
      </Field>

      <details className="group rounded-md border" open={hasHints || undefined}>
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 px-3 py-2.5 text-sm font-medium">
          <span>
            Planning hints <span className="font-normal text-muted-foreground">(optional)</span>
          </span>
          <ChevronDown className="size-4 text-muted-foreground transition-transform group-open:rotate-180" aria-hidden />
        </summary>
        <div className="space-y-4 border-t px-3 py-4">
          <HintFields hints={hints} setHint={setHint} errors={errors} />
        </div>
      </details>

      {formError ? (
        <p role="alert" className="text-sm text-destructive">
          {formError}
        </p>
      ) : null}

      <div className="flex gap-2">
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : submitLabel}
        </Button>
        {onCancel ? (
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
        ) : null}
      </div>
    </form>
  );
}

/** The planning-hint inputs, shared by the task form and New Research's Advanced options. */
export function HintFields({
  hints,
  setHint,
  errors,
}: {
  hints: HintFormValues;
  setHint: (key: keyof HintFormValues) => (value: string) => void;
  errors: TaskFormErrors;
}) {
  return (
    <>
      <p className="text-[13px] text-muted-foreground">
        The planner keeps these exactly. Limits are hard limits: a plan may stay below them
        but never above.
      </p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field id="target-count" label="Target count" error={errors.targetCount} hint="How many entities to find.">
          <Input id="target-count" inputMode="numeric" value={hints.targetCount} onChange={(e) => setHint("targetCount")(e.target.value)} aria-invalid={!!errors.targetCount} />
        </Field>
        <Field id="max-entities" label="Maximum entities" error={errors.maxEntities}>
          <Input id="max-entities" inputMode="numeric" value={hints.maxEntities} onChange={(e) => setHint("maxEntities")(e.target.value)} aria-invalid={!!errors.maxEntities} />
        </Field>
        <Field id="max-minutes" label="Maximum run time (minutes)" error={errors.maxMinutes}>
          <Input id="max-minutes" inputMode="numeric" value={hints.maxMinutes} onChange={(e) => setHint("maxMinutes")(e.target.value)} aria-invalid={!!errors.maxMinutes} />
        </Field>
        <Field id="max-cost" label="Maximum AI cost (USD)" error={errors.maxCost}>
          <Input id="max-cost" inputMode="decimal" value={hints.maxCost} onChange={(e) => setHint("maxCost")(e.target.value)} aria-invalid={!!errors.maxCost} />
        </Field>
      </div>
      <Field id="required-fields" label="Required data fields" error={errors.requiredFields} hint="Separate with commas, e.g. company name, website, total funding.">
        <Input id="required-fields" value={hints.requiredFields} onChange={(e) => setHint("requiredFields")(e.target.value)} aria-invalid={!!errors.requiredFields} />
      </Field>
      <Field id="verification" label="Verification requirements" hint="e.g. Confirm funding with two independent sources.">
        <Textarea id="verification" rows={2} value={hints.verificationRequirements} onChange={(e) => setHint("verificationRequirements")(e.target.value)} />
      </Field>
      <Field id="constraints" label="Scope and constraints" hint="e.g. Only companies founded after 2018; exclude subsidiaries.">
        <Textarea id="constraints" rows={2} value={hints.scopeConstraints} onChange={(e) => setHint("scopeConstraints")(e.target.value)} />
      </Field>
    </>
  );
}
