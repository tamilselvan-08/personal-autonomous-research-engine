import { apiRequest, buildUrl } from "@/lib/api-client";
import type {
  Activity,
  AskResult,
  BrowserStatus,
  ClaimFilter,
  Run,
  RunClaim,
  ReportMessage,
  RunChanges,
  RunReport,
  RunSource,
  RunSummary,
  ScheduleInput,
  AIModel,
  AIProvider,
  AppSettings,
  ConnectionTestResult,
  DiscoveredModels,
  ModelInput,
  ModelRole,
  ProviderCreateInput,
  ProviderHealth,
  ProviderTypes,
  ProviderUpdateInput,
  RoleRoute,
  RoutingPolicy,
  RoutingTestResult,
  UsageGroupBy,
  UsageRecord,
  UsageSummary,
  LoginResponse,
  Page,
  Project,
  ProjectInput,
  Readiness,
  Eligibility,
  PlanApproval,
  PlanDiff,
  PlanEdit,
  PlanReview,
  PlanStatus,
  PlanVersion,
  ResearchPlan,
  ResearchPlanSummary,
  ReviewEvent,
  ResearchTask,
  TaskInput,
  TaskSort,
  TaskStats,
  TaskStatus,
  User,
} from "@/types/api";

export interface TaskListParams {
  page?: number;
  pageSize?: number;
  q?: string;
  status?: TaskStatus[];
  projectId?: string;
  sort?: TaskSort;
}

export const api = {
  auth: {
    forgotPassword: (email: string) =>
      apiRequest<{ message: string }>("/auth/forgot-password", { method: "POST", body: { email } }),
    validateResetToken: (token: string) =>
      apiRequest<{ valid: boolean }>("/auth/reset-password/validate", { method: "POST", body: { token } }),
    resetPassword: (token: string, newPassword: string) =>
      apiRequest<{ message: string }>("/auth/reset-password", {
        method: "POST",
        body: { token, new_password: newPassword },
      }),
    me: () => apiRequest<User>("/auth/me"),
    login: (email: string, password: string) =>
      apiRequest<LoginResponse>("/auth/login", { method: "POST", body: { email, password } }),
    register: (email: string, password: string, display_name: string) =>
      apiRequest<User>("/auth/register", {
        method: "POST",
        body: { email, password, display_name },
      }),
    logout: () => apiRequest<void>("/auth/logout", { method: "POST" }),
  },
  tasks: {
    list: (p: TaskListParams = {}) =>
      apiRequest<Page<ResearchTask>>("/tasks", {
        query: {
          page: p.page,
          page_size: p.pageSize,
          q: p.q,
          status: p.status,
          project_id: p.projectId,
          sort: p.sort,
        },
      }),
    get: (id: string) => apiRequest<ResearchTask>(`/tasks/${id}`),
    create: (input: TaskInput) =>
      apiRequest<ResearchTask>("/tasks", { method: "POST", body: input }),
    update: (id: string, input: Partial<TaskInput>) =>
      apiRequest<ResearchTask>(`/tasks/${id}`, { method: "PATCH", body: input }),
    remove: (id: string) => apiRequest<void>(`/tasks/${id}`, { method: "DELETE" }),
    /** Rename a task. Allowed in every status: a title is only a label. */
    rename: (id: string, title: string) =>
      apiRequest<ResearchTask>(`/tasks/${id}/title`, { method: "PUT", body: { title } }),
    /** File a task in a project (or none, with null). Allowed in every status. */
    move: (id: string, projectId: string | null) =>
      apiRequest<ResearchTask>(`/tasks/${id}/project`, {
        method: "PUT",
        body: { project_id: projectId },
      }),
    stats: () => apiRequest<TaskStats>("/tasks/stats"),
    recentActivity: (limit = 8) =>
      apiRequest<Activity[]>("/tasks/recent-activity", { query: { limit } }),
  },
  projects: {
    list: (p: { page?: number; pageSize?: number; q?: string } = {}) =>
      apiRequest<Page<Project>>("/projects", {
        query: { page: p.page, page_size: p.pageSize, q: p.q },
      }),
    get: (id: string) => apiRequest<Project>(`/projects/${id}`),
    create: (input: ProjectInput) =>
      apiRequest<Project>("/projects", { method: "POST", body: input }),
    update: (id: string, input: Partial<ProjectInput>) =>
      apiRequest<Project>(`/projects/${id}`, { method: "PATCH", body: input }),
    remove: (id: string, detachTasks = false) =>
      apiRequest<void>(`/projects/${id}`, {
        method: "DELETE",
        query: { detach_tasks: detachTasks || undefined },
      }),
  },
  ai: {
    types: () => apiRequest<ProviderTypes>("/providers/types"),
    providers: () => apiRequest<AIProvider[]>("/providers"),
    createProvider: (input: ProviderCreateInput) =>
      apiRequest<AIProvider>("/providers", { method: "POST", body: input }),
    updateProvider: (id: string, input: ProviderUpdateInput) =>
      apiRequest<AIProvider>(`/providers/${id}`, { method: "PATCH", body: input }),
    deleteProvider: (id: string, force = false) =>
      apiRequest<void>(`/providers/${id}`, {
        method: "DELETE",
        query: { force: force || undefined },
      }),
    replaceKey: (id: string, apiKey: string) =>
      apiRequest<AIProvider>(`/providers/${id}/key`, { method: "PUT", body: { api_key: apiKey } }),
    removeKey: (id: string) => apiRequest<AIProvider>(`/providers/${id}/key`, { method: "DELETE" }),
    testConnection: (id: string, modelId?: string) =>
      apiRequest<ConnectionTestResult>(`/providers/${id}/test`, {
        method: "POST",
        body: modelId ? { model_id: modelId } : {},
      }),
    availableModels: (id: string) =>
      apiRequest<DiscoveredModels>(`/providers/${id}/available-models`),
    addModel: (providerId: string, input: ModelInput) =>
      apiRequest<AIModel>(`/providers/${providerId}/models`, { method: "POST", body: input }),
    updateModel: (id: string, input: Partial<ModelInput>) =>
      apiRequest<AIModel>(`/models/${id}`, { method: "PATCH", body: input }),
    deleteModel: (id: string, force = false) =>
      apiRequest<void>(`/models/${id}`, { method: "DELETE", query: { force: force || undefined } }),
    routes: () => apiRequest<{ roles: RoleRoute[] }>("/model-routes"),
    setRoute: (role: ModelRole, modelIds: string[]) =>
      apiRequest<{ roles: RoleRoute[] }>(`/model-routes/${role}`, {
        method: "PUT",
        body: { model_ids: modelIds },
      }),
    testRoute: (role: ModelRole) =>
      apiRequest<RoutingTestResult>(`/model-routes/${role}/test`, { method: "POST" }),
    policy: () => apiRequest<RoutingPolicy>("/routing-policy"),
    updatePolicy: (input: Partial<RoutingPolicy>) =>
      apiRequest<RoutingPolicy>("/routing-policy", { method: "PUT", body: input }),
    health: () =>
      apiRequest<{ window_hours: number; providers: ProviderHealth[] }>("/providers/health"),
    usage: (groupBy: UsageGroupBy = "provider") =>
      apiRequest<UsageSummary>("/usage", { query: { group_by: groupBy } }),
    usageRecords: (pageSize = 20) =>
      apiRequest<Page<UsageRecord>>("/usage/records", { query: { page_size: pageSize } }),
  },
  plans: {
    list: (taskId: string) => apiRequest<ResearchPlanSummary[]>(`/tasks/${taskId}/plans`),
    latest: (taskId: string) => apiRequest<ResearchPlan>(`/tasks/${taskId}/plans/latest`),
    get: (planId: string) => apiRequest<ResearchPlan>(`/research-plans/${planId}`),
    generate: (taskId: string, feedback?: string) =>
      apiRequest<ResearchPlan>(`/tasks/${taskId}/plans/generate`, {
        method: "POST",
        body: { feedback: feedback || null },
      }),
    regenerate: (planId: string, feedback?: string) =>
      apiRequest<ResearchPlan>(`/research-plans/${planId}/regenerate`, {
        method: "POST",
        body: { feedback: feedback || null },
      }),
  },
  review: {
    get: (planId: string) => apiRequest<PlanReview>(`/research-plans/${planId}/review`),
    save: (planId: string, body: { base_content_hash: string; plan: PlanEdit; change_summary?: string | null }) =>
      apiRequest<ResearchPlan>(`/research-plans/${planId}/review`, { method: "PUT", body }),
    decide: (
      planId: string,
      body: { action: "start_review" | "request_changes" | "reject"; expected_status: PlanStatus; comment?: string | null },
    ) => apiRequest<ResearchPlan>(`/research-plans/${planId}/review-decision`, { method: "POST", body }),
    versions: (planId: string) => apiRequest<PlanVersion[]>(`/research-plans/${planId}/versions`),
    compare: (planId: string, against: string) =>
      apiRequest<PlanDiff>(`/research-plans/${planId}/compare`, { query: { against } }),
    approve: (planId: string, body: { plan_version: number; content_hash: string; confirm: true; comment?: string | null }) =>
      apiRequest<PlanApproval>(`/research-plans/${planId}/approve`, { method: "POST", body }),
    revoke: (planId: string, body: { approval_id: string; reason?: string | null; confirm: true }) =>
      apiRequest<PlanApproval>(`/research-plans/${planId}/revoke-approval`, { method: "POST", body }),
    approvalHistory: (planId: string) =>
      apiRequest<PlanApproval[]>(`/research-plans/${planId}/approval-history`),
    reviewHistory: (planId: string) => apiRequest<ReviewEvent[]>(`/research-plans/${planId}/review-history`),
    eligibility: (taskId: string) => apiRequest<Eligibility>(`/tasks/${taskId}/execution-eligibility`),
  },
  runs: {
    start: (taskId: string) => apiRequest<Run>(`/tasks/${taskId}/runs`, { method: "POST" }),
    list: (taskId: string, page = 1, pageSize = 5) =>
      apiRequest<Page<RunSummary>>(`/tasks/${taskId}/runs`, {
        query: { page, page_size: pageSize },
      }),
    get: (runId: string) => apiRequest<Run>(`/runs/${runId}`),
    sources: (runId: string, page = 1, pageSize = 50) =>
      apiRequest<Page<RunSource>>(`/runs/${runId}/sources`, {
        query: { page, page_size: pageSize },
      }),
    claims: (runId: string, status: ClaimFilter = "all", page = 1, pageSize = 50) =>
      apiRequest<Page<RunClaim>>(`/runs/${runId}/claims`, {
        query: { status: status === "all" ? undefined : status, page, page_size: pageSize },
      }),
    report: (runId: string) => apiRequest<RunReport>(`/runs/${runId}/report`),
    /** Server-sent events URL for live status (open with `withCredentials: true`). */
    eventsUrl: (runId: string) => buildUrl(`/runs/${runId}/events`),
    setSchedule: (taskId: string, input: ScheduleInput) =>
      apiRequest<ResearchTask>(`/tasks/${taskId}/schedule`, { method: "PUT", body: input }),
    clearSchedule: (taskId: string) =>
      apiRequest<ResearchTask>(`/tasks/${taskId}/schedule`, { method: "DELETE" }),
    pauseSchedule: (taskId: string) =>
      apiRequest<ResearchTask>(`/tasks/${taskId}/schedule/pause`, { method: "POST" }),
    resumeSchedule: (taskId: string) =>
      apiRequest<ResearchTask>(`/tasks/${taskId}/schedule/resume`, { method: "POST" }),
    cancel: (runId: string) => apiRequest<Run>(`/runs/${runId}/cancel`, { method: "POST" }),
    /** What changed since the previous completed run (404 NO_PREVIOUS_RUN when there is none). */
    changes: (runId: string) => apiRequest<RunChanges>(`/runs/${runId}/changes`),
    messages: (runId: string) => apiRequest<ReportMessage[]>(`/runs/${runId}/messages`),
    ask: (runId: string, question: string) =>
      apiRequest<AskResult>(`/runs/${runId}/ask`, { method: "POST", body: { question } }),
  },
  browser: {
    status: (windowHours = 24) =>
      apiRequest<BrowserStatus>(`/browser/status?window_hours=${windowHours}`),
  },
  system: {
    ready: () => apiRequest<Readiness>("/health/ready"),
    settings: () => apiRequest<AppSettings>("/settings"),
  },
};

export const queryKeys = {
  me: ["me"] as const,
  tasks: ["tasks"] as const,
  taskList: (p: TaskListParams) => ["tasks", "list", p] as const,
  task: (id: string) => ["tasks", "detail", id] as const,
  taskStats: ["tasks", "stats"] as const,
  activity: ["tasks", "activity"] as const,
  projects: ["projects"] as const,
  projectList: (p: object) => ["projects", "list", p] as const,
  project: (id: string) => ["projects", "detail", id] as const,
  ai: ["ai"] as const,
  aiTypes: ["ai", "types"] as const,
  aiProviders: ["ai", "providers"] as const,
  aiRoutes: ["ai", "routes"] as const,
  aiPolicy: ["ai", "policy"] as const,
  aiHealth: ["ai", "health"] as const,
  aiUsage: (groupBy: string) => ["ai", "usage", groupBy] as const,
  aiUsageRecords: ["ai", "usage-records"] as const,
  plans: (taskId: string) => ["tasks", "plans", taskId] as const,
  plan: (planId: string) => ["plans", planId] as const,
  review: (planId: string) => ["plans", planId, "review"] as const,
  planVersions: (planId: string) => ["plans", planId, "versions"] as const,
  compare: (planId: string, against: string) => ["plans", planId, "compare", against] as const,
  approvalHistory: (planId: string) => ["plans", planId, "approvals"] as const,
  reviewHistory: (planId: string) => ["plans", planId, "events"] as const,
  runs: (taskId: string) => ["tasks", "runs", taskId] as const,
  run: (runId: string) => ["runs", runId] as const,
  runSources: (runId: string) => ["runs", runId, "sources"] as const,
  runClaims: (runId: string, status: string) => ["runs", runId, "claims", status] as const,
  runReport: (runId: string) => ["runs", runId, "report"] as const,
  runMessages: (runId: string) => ["runs", runId, "messages"] as const,
  runChanges: (runId: string) => ["runs", runId, "changes"] as const,
  browserStatus: (windowHours: number) => ["browser", "status", windowHours] as const,
  ready: ["system", "ready"] as const,
  settings: ["system", "settings"] as const,
};
