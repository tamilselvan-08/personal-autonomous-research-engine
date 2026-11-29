import type { TaskHints, TaskInput } from "@/types/api";

export const TASK_LIMITS = {
  titleMax: 200,
  objectiveMin: 10,
  objectiveMax: 5000,
  descriptionMax: 10000,
} as const;

/** Planning hints as typed in the form (strings; blank = not set). */
export interface HintFormValues {
  targetCount: string;
  requiredFields: string; // comma- or line-separated
  verificationRequirements: string;
  scopeConstraints: string;
  maxEntities: string;
  maxMinutes: string;
  maxCost: string;
}

export const EMPTY_HINTS: HintFormValues = {
  targetCount: "",
  requiredFields: "",
  verificationRequirements: "",
  scopeConstraints: "",
  maxEntities: "",
  maxMinutes: "",
  maxCost: "",
};

export interface TaskFormValues {
  title: string;
  objective: string;
  description: string;
  projectId: string;
  hints?: HintFormValues;
}

type HintErrorKey = "targetCount" | "requiredFields" | "maxEntities" | "maxMinutes" | "maxCost";
export type TaskFormErrors = Partial<
  Record<"title" | "objective" | "description" | HintErrorKey, string>
>;

export function hintsToForm(hints: TaskHints | undefined | null): HintFormValues {
  if (!hints) return { ...EMPTY_HINTS };
  const num = (n: number | null) => (n == null ? "" : String(n));
  return {
    targetCount: num(hints.target_count),
    requiredFields: hints.required_fields.join(", "),
    verificationRequirements: hints.verification_requirements ?? "",
    scopeConstraints: hints.scope_constraints ?? "",
    maxEntities: num(hints.max_target_entities),
    maxMinutes: num(hints.max_execution_minutes),
    maxCost: num(hints.max_ai_cost_usd),
  };
}

export function splitFields(value: string): string[] {
  return value
    .split(/[,\n]/)
    .map((f) => f.trim())
    .filter(Boolean);
}

function checkInt(value: string, label: string): string | undefined {
  if (!value.trim()) return undefined;
  const n = Number(value);
  if (!Number.isInteger(n) || n < 1) return `${label} must be a whole number of at least 1.`;
  return undefined;
}

function validateHints(h: HintFormValues): TaskFormErrors {
  const errors: TaskFormErrors = {};
  const set = (key: HintErrorKey, message: string | undefined) => {
    if (message) errors[key] = message;
  };
  set("targetCount", checkInt(h.targetCount, "Target count"));
  set("maxEntities", checkInt(h.maxEntities, "Maximum entities"));
  set("maxMinutes", checkInt(h.maxMinutes, "Maximum minutes"));
  if (h.maxCost.trim()) {
    const cost = Number(h.maxCost);
    if (!Number.isFinite(cost) || cost < 0) errors.maxCost = "Maximum cost must be 0 or more.";
  }
  const fields = splitFields(h.requiredFields);
  if (fields.length > 30) errors.requiredFields = "At most 30 fields.";
  else if (fields.some((f) => f.length > 100)) errors.requiredFields = "Each field name can be at most 100 characters.";
  return errors;
}

export function toHints(h: HintFormValues): TaskHints {
  const int = (v: string) => (v.trim() ? Number(v) : null);
  return {
    target_count: int(h.targetCount),
    required_fields: splitFields(h.requiredFields),
    verification_requirements: h.verificationRequirements.trim() || null,
    scope_constraints: h.scopeConstraints.trim() || null,
    max_target_entities: int(h.maxEntities),
    max_execution_minutes: int(h.maxMinutes),
    max_ai_cost_usd: h.maxCost.trim() ? Number(h.maxCost) : null,
  };
}

/** Client-side checks mirroring the API schema, for instant feedback. The API stays authoritative. */
export function validateTaskForm(values: TaskFormValues): TaskFormErrors {
  const errors: TaskFormErrors = {};
  const title = values.title.trim();
  const objective = values.objective.trim();
  if (!title) errors.title = "Title is required.";
  else if (title.length > TASK_LIMITS.titleMax)
    errors.title = `Title must be at most ${TASK_LIMITS.titleMax} characters.`;
  if (!objective) errors.objective = "Describe what you want researched.";
  else if (objective.length < TASK_LIMITS.objectiveMin)
    errors.objective = `Objective must be at least ${TASK_LIMITS.objectiveMin} characters.`;
  else if (objective.length > TASK_LIMITS.objectiveMax)
    errors.objective = `Objective must be at most ${TASK_LIMITS.objectiveMax} characters.`;
  if (values.description.length > TASK_LIMITS.descriptionMax)
    errors.description = `Notes must be at most ${TASK_LIMITS.descriptionMax} characters.`;
  return values.hints ? { ...errors, ...validateHints(values.hints) } : errors;
}

export function toTaskInput(values: TaskFormValues): TaskInput {
  const description = values.description.trim();
  return {
    title: values.title.trim(),
    objective: values.objective.trim(),
    description: description || null,
    project_id: values.projectId || null,
    ...(values.hints ? { hints: toHints(values.hints) } : {}),
  };
}
