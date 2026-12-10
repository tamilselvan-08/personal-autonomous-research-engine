// Types mirror the backend Pydantic schemas (apps/api/app/schemas).

export const TASK_STATUSES = [
  "draft",
  "planning",
  "awaiting_approval",
  "approved",
  "queued",
  "running",
  "paused",
  "completed",
  "failed",
  "cancelled",
] as const;

export type TaskStatus = (typeof TASK_STATUSES)[number];

export interface User {
  id: string;
  email: string;
  display_name: string;
  created_at: string;
}

export interface LoginResponse {
  user: User;
  access_token: string;
  token_type: string;
  expires_at: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface Project {
  id: string;
  name: string;
  description: string | null;
  task_count: number;
  created_at: string;
  updated_at: string;
}

export interface ProjectSummary {
  id: string;
  name: string;
}

export interface ResearchTask {
  id: string;
  title: string;
  objective: string;
  description: string | null;
  status: TaskStatus;
  project_id: string | null;
  project: ProjectSummary | null;
  hints: TaskHints;
  status_changed_at: string;
  created_at: string;
  updated_at: string;
  is_editable: boolean;
  is_deletable: boolean;
  /** Recurring schedule (migration 0010); set with PUT /tasks/{id}/schedule. */
  schedule_interval_minutes?: number | null;
  next_run_at?: string | null;
  max_runs?: number | null;
  runs_completed?: number;
  /** Set while the user has paused the schedule. */
  schedule_paused_at?: string | null;
}

export interface TaskStats {
  total: number;
  by_status: Record<TaskStatus, number>;
  active: number;
  completed: number;
  failed: number;
}

export interface Activity {
  id: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  data: Record<string, unknown>;
  created_at: string;
}

export type TaskSort = "updated_desc" | "created_desc" | "created_asc" | "title_asc";

export interface TaskInput {
  title: string;
  objective: string;
  description: string | null;
  project_id: string | null;
  hints?: Partial<TaskHints>;
}

export interface ProjectInput {
  name: string;
  description: string | null;
}

export interface CheckResult {
  status: "ok" | "error";
  latency_ms: number | null;
  detail: string | null;
}

export interface Readiness {
  status: "ok" | "degraded";
  checks: Record<string, CheckResult>;
}

export interface AppSettings {
  app_name: string;
  version: string;
  environment: string;
  registration_enabled: boolean;
  api_base_url: string;
  server_time: string;
  default_timezone: string;
  python_version: string;
  database: {
    status: "ok" | "error";
    version: string | null;
    latency_ms: number | null;
    migration_revision: string | null;
  };
  features: {
    ai_providers: boolean;
    research_planning: boolean;
    research_execution: boolean;
    browser_manager: boolean;
    scheduling: boolean;
  };
}

export interface FieldError {
  loc: (string | number)[];
  msg: string;
  type: string;
}

// --- AI providers (apps/api/app/schemas/ai.py) ----------------------------------------

export const PROVIDER_TYPES = [
  "openai",
  "anthropic",
  "gemini",
  "xai",
  "deepseek",
  "mistral",
  "openai_compatible",
] as const;
export type ProviderType = (typeof PROVIDER_TYPES)[number];

export const MODEL_ROLES = [
  "default",
  "planner",
  "researcher",
  "extractor",
  "verifier",
  "summarizer",
] as const;
export type ModelRole = (typeof MODEL_ROLES)[number];

export const MODEL_CAPABILITIES = ["json", "vision", "tools", "reasoning"] as const;
export type ModelCapability = (typeof MODEL_CAPABILITIES)[number];

export type ConnectionStatus = "connected" | "failing" | "not_tested" | "disabled";

export type HealthState =
  | "unknown"
  | "healthy"
  | "degraded"
  | "down"
  | "invalid_credentials"
  | "quota_exhausted"
  | "misconfigured";

export interface ProviderTypeInfo {
  type: ProviderType;
  label: string;
  protocol: string;
  default_base_url: string | null;
  requires_base_url: boolean;
  api_key_required: boolean;
  allow_http: boolean;
  key_hint: string;
  docs_url: string | null;
  model_examples: string[];
  verification: "mocked" | "live";
}

export interface ProviderTypes {
  encryption_configured: boolean;
  types: ProviderTypeInfo[];
}

export interface AIModel {
  id: string;
  provider_id: string;
  model_identifier: string;
  display_name: string | null;
  context_window: number | null;
  input_price_per_mtok: string | null;
  output_price_per_mtok: string | null;
  supports_json: boolean;
  capabilities: ModelCapability[];
  enabled: boolean;
  health_state: HealthState;
  last_error_class: string | null;
  last_error_message: string | null;
  last_error_at: string | null;
  last_success_at: string | null;
  circuit_open: boolean;
  route_roles: ModelRole[];
  created_at: string;
  updated_at: string;
}

export interface AIProvider {
  id: string;
  provider_type: ProviderType;
  provider_label: string;
  display_name: string;
  base_url: string | null;
  effective_base_url: string;
  enabled: boolean;
  has_key: boolean;
  key_masked: string | null;
  key_updated_at: string | null;
  health_state: HealthState;
  connection_status: ConnectionStatus;
  consecutive_failures: number;
  last_error_class: string | null;
  last_error_message: string | null;
  last_error_at: string | null;
  last_success_at: string | null;
  last_tested_at: string | null;
  verification: "mocked" | "live";
  models: AIModel[];
  created_at: string;
  updated_at: string;
}

export interface ModelInput {
  model_identifier: string;
  display_name?: string | null;
  context_window?: number | null;
  input_price_per_mtok?: string | null;
  output_price_per_mtok?: string | null;
  supports_json?: boolean;
  capabilities?: ModelCapability[];
  enabled?: boolean;
}

export interface ProviderCreateInput {
  provider_type: ProviderType;
  display_name: string;
  api_key?: string;
  base_url?: string | null;
  models: ModelInput[];
}

export interface ProviderUpdateInput {
  display_name?: string;
  base_url?: string | null;
  enabled?: boolean;
}

export interface ConnectionTestResult {
  ok: boolean;
  provider_id: string;
  model_identifier: string;
  latency_ms: number;
  error_class: string | null;
  error_hint: string | null;
  message: string;
  http_status: number | null;
  health_state: HealthState;
  tested_at: string;
}

export interface DiscoveredModel {
  id: string;
  display_name: string | null;
  context_window: number | null;
  configured: boolean;
}

export interface DiscoveredModels {
  ok: boolean;
  models: DiscoveredModel[];
  error_class: string | null;
  message: string | null;
}

export interface RouteEntry {
  position: number;
  model_id: string;
  model_identifier: string;
  model_display_name: string | null;
  provider_id: string;
  provider_name: string;
  provider_type: ProviderType;
  available: boolean;
  unavailable_reason: string | null;
  health_state: HealthState;
}

export interface RoleRoute {
  role: ModelRole;
  uses_default: boolean;
  entries: RouteEntry[];
}

export interface RoutingPolicy {
  max_retries: number;
  max_retry_after_seconds: number;
  fallback_on_rate_limit: boolean;
  fallback_on_quota_exhausted: boolean;
}

export interface RoutingAttempt {
  provider_name: string;
  model_identifier: string;
  model_id: string | null;
  outcome: "success" | "retry" | "fallback" | "error" | "skipped";
  attempt: number | null;
  error_class: string | null;
  message: string | null;
  http_status: number | null;
  latency_ms: number | null;
}

export interface RoutingTestResult {
  ok: boolean;
  role: ModelRole;
  provider_name: string | null;
  model_identifier: string | null;
  latency_ms: number | null;
  used_fallback: boolean;
  error_code: string | null;
  error_class: string | null;
  message: string | null;
  attempts: RoutingAttempt[];
}

export interface ProviderHealth {
  provider_id: string;
  display_name: string;
  provider_type: ProviderType;
  enabled: boolean;
  health_state: HealthState;
  last_error_class: string | null;
  last_error_message: string | null;
  last_error_at: string | null;
  last_success_at: string | null;
  last_tested_at: string | null;
  window_hours: number;
  calls: number;
  successes: number;
  failures: number;
  success_rate: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
}

export interface UsageRow {
  key: string;
  label: string;
  calls: number;
  successes: number;
  failures: number;
  input_tokens: number;
  output_tokens: number;
  est_cost_usd: string | null;
  avg_latency_ms: number | null;
}

export type UsageGroupBy = "provider" | "model" | "day" | "purpose" | "outcome";

export interface UsageSummary {
  date_from: string;
  date_to: string;
  group_by: UsageGroupBy;
  rows: UsageRow[];
  totals: UsageRow;
}

export interface UsageRecord {
  id: string;
  created_at: string;
  call_id: string;
  provider_id: string | null;
  provider_name: string;
  provider_type: string;
  model_identifier: string;
  role: string;
  purpose: string;
  attempt: number;
  outcome: string;
  error_class: string | null;
  http_status: number | null;
  latency_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  est_cost_usd: string | null;
}

export interface ErrorEnvelope {
  error: {
    code: string;
    message: string;
    details: { fields?: FieldError[] } & Record<string, unknown>;
    request_id: string | null;
  };
}

// --- Research planner (Phase 3) -------------------------------------------------------

export interface TaskHints {
  target_count: number | null;
  required_fields: string[];
  verification_requirements: string | null;
  scope_constraints: string | null;
  max_target_entities: number | null;
  max_execution_minutes: number | null;
  max_ai_cost_usd: number | null;
}

export type PlanLevel = "high" | "medium" | "low";

export interface PlanScope {
  research_topic: string;
  geographic_scope: string | null;
  time_period: string | null;
  target_entity_count: number | null;
  target_entity_type: string | null;
  inclusion_criteria: string[];
  exclusion_criteria: string[];
  assumptions: string[];
  limitations: string[];
}

export interface ResearchQuestion {
  question_id: string;
  research_question: string;
  purpose: string;
  related_fields: string[];
}

export interface PlanDataField {
  field_name: string;
  field_description: string;
  data_type: string;
  required: boolean;
  verification_required: boolean;
  expected_source_types: string[];
  extraction_instructions: string;
  user_requested: boolean;
}

export interface PlanSubtask {
  subtask_id: string;
  title: string;
  description: string;
  objective: string;
  search_queries: string[];
  target_entities: string[];
  required_fields: string[];
  expected_output: string;
  source_requirements: string[];
  dependencies: string[];
  priority: PlanLevel;
}

export interface SourceCategory {
  category: string;
  why_relevant: string;
  information_provided: string;
  expected_reliability: PlanLevel;
  independent_verification_required: boolean;
}

export interface VerificationStrategy {
  fields_requiring_verification: string[];
  min_independent_sources: number;
  source_independence_rules: string[];
  conflict_detection: string[];
  missing_data_handling: string[];
  evidence_requirements: string[];
  confidence_criteria: string[];
}

export interface PlanLimits {
  max_target_entities: number;
  max_subtasks: number;
  max_search_queries: number;
  max_pages_per_entity: number;
  max_depth: number;
  max_execution_minutes: number;
  max_ai_cost_usd: number;
  stop_conditions: string[];
}

export interface LimitSource {
  limit: string;
  value: number;
  source: "user" | "planner" | "default" | "ceiling" | "plan_size";
  note: string | null;
}

export interface EstimateRange {
  low: number;
  high: number;
  unit: string;
}

export interface ResourceEstimates {
  kind: "estimate";
  subtask_count: number;
  search_query_count: number;
  target_entities: number;
  potential_sources: EstimateRange;
  pages_to_fetch: EstimateRange;
  extracted_values: EstimateRange;
  duration_minutes: EstimateRange;
  ai_cost_usd: EstimateRange | null;
  ai_cost_basis: string;
  basis: string[];
}

export interface PlanRisks {
  research_difficulties: string[];
  data_availability_risks: string[];
  source_reliability_risks: string[];
  ambiguous_requirements: string[];
  duplication_risks: string[];
  scope_limitations: string[];
  recommendations: string[];
}

export interface ResearchPlanContent {
  schema_version: number;
  title: string;
  objective_summary: string;
  scope: PlanScope;
  research_questions: ResearchQuestion[];
  data_fields: PlanDataField[];
  suggested_fields: PlanDataField[];
  subtasks: PlanSubtask[];
  source_strategy: { categories: SourceCategory[]; notes: string[] };
  verification_strategy: VerificationStrategy;
  limits: PlanLimits;
  limit_sources: LimitSource[];
  estimates: ResourceEstimates;
  risks: PlanRisks;
}

export interface ResearchPlanSummary {
  id: string;
  task_id: string;
  version: number;
  status: PlanStatus;
  source: "generated" | "regenerated" | "edited";
  title: string;
  content_hash: string;
  planner_provider: string;
  planner_model: string;
  routing_role: string;
  created_at: string;
}

export interface ResearchPlan extends ResearchPlanSummary {
  parent_plan_id: string | null;
  schema_version: number;
  prompt_version: string;
  feedback: string | null;
  objective_summary: string;
  content: ResearchPlanContent;
  validation: { warnings: string[]; repairs: number };
  generation: {
    attempts: number;
    latency_ms: number;
    input_tokens: number | null;
    output_tokens: number | null;
    est_cost_usd: string | null;
    used_fallback: boolean;
  };
  input_snapshot: Record<string, unknown>;
  is_latest: boolean;
}

// --- Plan review & approval (Phase 4) -------------------------------------------------

export const PLAN_STATUSES = [
  "generated",
  "under_review",
  "changes_requested",
  "approved",
  "rejected",
  "superseded",
  "approval_revoked",
] as const;
export type PlanStatus = (typeof PLAN_STATUSES)[number];

export type ReviewActionName =
  | "start_review"
  | "request_changes"
  | "reject"
  | "edit"
  | "approve"
  | "revoke_approval";

export interface PlanApproval {
  id: string;
  plan_id: string;
  task_id: string;
  plan_version: number;
  content_hash: string;
  status: "active" | "revoked" | "superseded";
  approved_by: string | null;
  approved_by_name: string | null;
  approved_at: string;
  limits_snapshot: Record<string, unknown>;
  revoked_at: string | null;
  revoked_by: string | null;
  revoked_by_name: string | null;
  revocation_reason: string | null;
  superseded_at: string | null;
}

export interface ReviewEvent {
  id: string;
  action: string;
  plan_id: string | null;
  plan_version: number | null;
  actor_name: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

export interface PlanVersion extends ResearchPlanSummary {
  parent_plan_id: string | null;
  status_changed_at: string;
  is_latest: boolean;
  is_approved: boolean;
}

export interface Eligibility {
  task_id: string;
  eligible: boolean;
  plan_id: string | null;
  plan_version: number | null;
  approval_id: string | null;
  content_hash: string | null;
  reasons: { code: string; message: string }[];
  checked_at: string;
}

export interface PlanReview {
  plan: ResearchPlan;
  status_changed_at: string;
  updated_at: string;
  task_title: string;
  task_objective: string;
  task_status: TaskStatus;
  task_hints: TaskHints;
  latest_version: number;
  allowed_actions: ReviewActionName[];
  active_approval: PlanApproval | null;
  eligibility: Eligibility;
}

export interface FieldChange {
  field: string;
  before: unknown;
  after: unknown;
}

export interface ListDiff {
  added: string[];
  removed: string[];
  changed: { key: string; changes: FieldChange[] }[];
}

export interface PlanDiff {
  scalars: FieldChange[];
  data_fields: ListDiff;
  suggested_fields: ListDiff;
  research_questions: ListDiff;
  subtasks: ListDiff;
  source_categories: ListDiff;
  scope: FieldChange[];
  verification_strategy: FieldChange[];
  limits: FieldChange[];
  risks: FieldChange[];
  identical: boolean;
}

export type EditableField = Omit<PlanDataField, "user_requested">;

/** A plan as sent from the review editor (server derives requested flags and estimates). */
export interface PlanEdit {
  title: string;
  objective_summary: string;
  scope: PlanScope;
  research_questions: ResearchQuestion[];
  data_fields: EditableField[];
  suggested_fields: EditableField[];
  subtasks: PlanSubtask[];
  source_strategy: { categories: SourceCategory[]; notes: string[] };
  verification_strategy: VerificationStrategy;
  limits: PlanLimits;
  risks: PlanRisks;
}

// --- runs (Execution API, migration 0010) -------------------------------------------------------

export type RunStatus = "queued" | "running" | "completed" | "failed" | "cancelled";

export interface RunSummary {
  id: string;
  task_id: string;
  status: RunStatus;
  trigger: "manual" | "schedule";
  plan_version: number;
  attempt: number;
  max_attempts: number;
  current_step: string | null;
  scheduled_for: string;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
  error_code: string | null;
  report_id: string | null;
}

export interface Run extends RunSummary {
  completed_steps: string[];
  stop_reason: string | null;
  checkpoint_at: string | null;
  error_message: string | null;
  /** Source counts by status (captured, failed, blocked, …). */
  sources: Record<string, number>;
  claims: { supported: number; unsupported: number; extraction_failed: number };
}

export interface RunSource {
  id: string;
  citation_id: string | null;
  url: string;
  final_url: string | null;
  title: string | null;
  status: string;
  reason: string | null;
  method: string;
  http_status: number | null;
  fetched_at: string;
  content_hash: string | null;
  text_chars: number | null;
  search_query: string | null;
}

export type ClaimFilter = "supported" | "unsupported" | "all";

export interface RunClaim {
  id: string;
  source_id: string;
  citation_id: string;
  entity_name: string;
  field_name: string;
  value: string;
  quote: string;
  status: "supported" | "unsupported";
  reason: string | null;
  created_at: string;
}

export interface CitedSource {
  id: string;
  url: string;
  title: string | null;
}

/** One turn of a report's follow-up thread. Answers passed the Citation Guard. */
export interface ChangeSource {
  url: string;
  title: string;
}

export interface ChangedSource {
  id: string;
  previous_id?: string;
  title: string;
}

export interface ValueChange {
  entity: string;
  field: string;
  value?: string;
  id?: string;
  previous_value?: string;
  previous_id?: string;
}

export interface RunDiff {
  counts: Record<
    | "new_sources"
    | "removed_sources"
    | "changed_sources"
    | "new_values"
    | "changed_values"
    | "removed_values",
    number
  >;
  new_sources: ChangedSource[];
  removed_sources: ChangedSource[];
  changed_sources: ChangedSource[];
  new_values: ValueChange[];
  changed_values: ValueChange[];
  removed_values: ValueChange[];
}

/** What changed since the previous completed run. S ids are this run's sources, P ids the
 * previous run's. */
export interface RunChanges {
  run_id: string;
  previous_run: { id: string; finished_at: string | null };
  counts: RunDiff["counts"];
  diff: RunDiff;
  summary_markdown: string | null;
  model_identifier: string | null;
  sources: Record<string, ChangeSource>;
  previous_sources: Record<string, ChangeSource>;
}

export interface ReportMessage {
  id: string;
  run_id: string;
  role: "user" | "assistant";
  content_markdown: string;
  cited_numbers: number[];
  sources: CitedSource[];
  model_identifier: string | null;
  created_at: string;
}

export interface AskResult {
  question: ReportMessage;
  answer: ReportMessage;
}

export interface RunReport {
  id: string;
  run_id: string;
  task_id: string;
  title: string;
  content_markdown: string;
  sources: CitedSource[];
  content_hash: string;
  prompt_version: string;
  provider_name: string | null;
  model_identifier: string | null;
  est_cost_usd: string | null;
  created_at: string;
}

export interface ScheduleInput {
  interval_minutes: number;
  max_runs?: number | null;
  start_at?: string | null;
}

// --- Browser Manager (GET /browser/status, migration 0011) ---------------------------------------

export type SourceOutcome =
  | "captured"
  | "blocked"
  | "robots_disallowed"
  | "unsafe_url"
  | "skipped"
  | "failed";

export interface WorkerHealth {
  status: "online" | "offline" | "unknown";
  last_seen_at: string | null;
  jobs_ongoing: number | null;
  queued_jobs: number | null;
  detail: string;
}

export interface FetchConfig {
  fetch_timeout_seconds: number;
  fetch_max_bytes: number;
  fetch_max_text_chars: number;
  fetch_domain_interval_seconds: number;
  fetch_allowed_ports: number[];
  fetch_user_agent: string;
  robots_cache_seconds: number;
  search_results_per_query: number;
  run_max_sources: number;
  worker_max_jobs: number;
  worker_job_timeout_seconds: number;
  run_lease_seconds: number;
  run_max_attempts: number;
  run_cancel_check_seconds: number;
}

export interface DomainCooldown {
  domain: string;
  next_allowed_at: string;
  seconds_remaining: number;
}

export interface DomainStats extends Record<SourceOutcome, number> {
  domain: string;
  total: number;
  last_fetched_at: string;
}

export interface BrowserStatus {
  generated_at: string;
  worker: WorkerHealth;
  runs: { queued: number; running: number };
  config: FetchConfig;
  cooldowns: DomainCooldown[];
  recent: {
    window_hours: number;
    since: string;
    totals: Record<SourceOutcome, number>;
    truncated: boolean;
    domains: DomainStats[];
  };
}
