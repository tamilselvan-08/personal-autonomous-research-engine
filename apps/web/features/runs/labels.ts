/** Plain-language labels for run steps, statuses and the backend's stable codes. */

export const RUN_STEPS = ["search", "fetch", "extract", "format", "verify", "finish"] as const;
export type RunStep = (typeof RUN_STEPS)[number];

export const STEP_LABELS: Record<RunStep, { title: string; hint: string }> = {
  search: { title: "Search", hint: "Finding candidate pages" },
  fetch: { title: "Read pages", hint: "Reading pages safely and saving sources" },
  extract: { title: "Extract", hint: "Pulling field values with exact quotes" },
  format: { title: "Write report", hint: "Drafting the report from verified values" },
  verify: { title: "Verify citations", hint: "Checking every citation and link" },
  finish: { title: "Finish", hint: "Summarising the run" },
};

export const TERMINAL_RUN_STATUSES = new Set(["completed", "failed", "cancelled"]);

export const RUN_STATUS_LABELS: Record<
  string,
  { label: string; tone: "neutral" | "info" | "warning" | "success" | "danger" }
> = {
  queued: { label: "Queued", tone: "neutral" },
  running: { label: "Running", tone: "info" },
  completed: { label: "Completed", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  cancelled: { label: "Cancelled", tone: "warning" },
};

export const SOURCE_STATUS_LABELS: Record<string, string> = {
  captured: "Captured",
  failed: "Failed",
  blocked: "Blocked",
  skipped: "Skipped",
  unsafe_url: "Unsafe URL",
  robots_disallowed: "Disallowed by robots.txt",
};

export const CLAIM_REASONS: Record<string, string> = {
  QUOTE_NOT_IN_SOURCE: "The quote was not found on the page",
  VALUE_NOT_IN_QUOTE: "The value does not appear in its quote",
  UNKNOWN_FIELD: "Not a field of the approved plan",
  EMPTY_VALUE: "No value was given",
  EMPTY_QUOTE: "No quote was given",
};

export const STOP_REASONS: Record<string, string> = {
  TIME_LIMIT: "The run reached the plan's time limit, so it stopped early with what it had.",
  AI_BUDGET: "The run reached the plan's AI cost limit, so it stopped early with what it had.",
};

export const RUN_ERRORS: Record<string, string> = {
  REPORT_REJECTED:
    "The report draft cited a source or link the run didn't capture, so the Citation Guard rejected it. Nothing unverified was saved.",
  AI_NOT_CONFIGURED: "No AI model is set up for extraction or report writing. Add one in AI providers.",
  AI_PROVIDER_CONFIG_ERROR: "The AI provider rejected its configuration (for example, a bad key).",
  WORKER_LOST: "The worker stopped responding and no attempts were left.",
  RUN_STEP_FAILED: "A step kept failing after all retry attempts.",
  RUN_PLAN_MISSING: "The approved plan for this run no longer exists.",
  RUN_PLAN_ALTERED: "The approved plan changed after approval, so the run stopped.",
  RUN_PLAN_INVALID: "The approved plan could not be read for this run.",
};

export function claimReason(code: string | null): string | null {
  return code ? (CLAIM_REASONS[code] ?? code) : null;
}

export function runError(code: string | null): string | null {
  return code ? (RUN_ERRORS[code] ?? code.replaceAll("_", " ").toLowerCase()) : null;
}
