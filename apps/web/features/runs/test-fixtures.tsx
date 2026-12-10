import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { vi } from "vitest";

import { TASK } from "@/features/plans/test-fixtures";
import type {
  Page,
  ResearchTask,
  Run,
  RunClaim,
  ReportMessage,
  RunChanges,
  RunReport,
  RunSource,
  RunSummary,
} from "@/types/api";

/** Shared test data and fakes for the runs UI tests. */

export const APPROVED_TASK: ResearchTask = { ...TASK, status: "approved", is_editable: false };

export function makeRun(overrides: Partial<Run> = {}): Run {
  return {
    id: "r1",
    task_id: "t1",
    status: "queued",
    trigger: "manual",
    plan_version: 1,
    attempt: 0,
    max_attempts: 3,
    current_step: null,
    scheduled_for: "2026-12-10T10:00:00Z",
    started_at: null,
    finished_at: null,
    created_at: "2026-12-10T10:00:00Z",
    error_code: null,
    report_id: null,
    completed_steps: [],
    stop_reason: null,
    checkpoint_at: null,
    error_message: null,
    sources: { captured: 0, failed: 0, blocked: 0, skipped: 0, unsafe_url: 0, robots_disallowed: 0 },
    claims: { supported: 0, unsupported: 0, extraction_failed: 0 },
    ...overrides,
  };
}

export const FINISHED_RUN = makeRun({
  status: "completed",
  attempt: 1,
  current_step: null,
  started_at: "2026-12-10T10:00:01Z",
  finished_at: "2026-12-10T10:02:00Z",
  checkpoint_at: "2026-12-10T10:02:00Z",
  completed_steps: ["search", "fetch", "extract", "format", "verify", "finish"],
  report_id: "rep1",
  sources: { captured: 2, failed: 1, blocked: 0, skipped: 0, unsafe_url: 0, robots_disallowed: 0 },
  claims: { supported: 1, unsupported: 1, extraction_failed: 0 },
});

export const SOURCES: RunSource[] = [
  {
    id: "src1",
    citation_id: "S1",
    url: "https://acme.example/about",
    final_url: "https://acme.example/about",
    title: "About Acme",
    status: "captured",
    reason: null,
    method: "browser",
    http_status: 200,
    fetched_at: "2026-12-10T10:00:30Z",
    content_hash: "a".repeat(64),
    text_chars: 1200,
    search_query: "acme funding",
  },
  {
    id: "src2",
    citation_id: "S2",
    url: "https://beta.example/news",
    final_url: null,
    title: "Beta news",
    status: "captured",
    reason: null,
    method: "browser",
    http_status: 200,
    fetched_at: "2026-12-10T10:00:40Z",
    content_hash: "b".repeat(64),
    text_chars: 900,
    search_query: "beta funding",
  },
  {
    id: "src3",
    citation_id: null,
    url: "https://blocked.example/",
    final_url: null,
    title: null,
    status: "failed",
    reason: "HTTP_500",
    method: "browser",
    http_status: 500,
    fetched_at: "2026-12-10T10:00:50Z",
    content_hash: null,
    text_chars: null,
    search_query: "beta funding",
  },
];

export const CLAIMS: RunClaim[] = [
  {
    id: "c1",
    source_id: "src1",
    citation_id: "S1",
    entity_name: "Acme",
    field_name: "total_funding_usd",
    value: "10 million dollars",
    quote: "Acme raised 10 million dollars",
    status: "supported",
    reason: null,
    created_at: "2026-12-10T10:01:00Z",
  },
  {
    id: "c2",
    source_id: "src2",
    citation_id: "S2",
    entity_name: "Beta",
    field_name: "website",
    value: "beta.example",
    quote: "Beta's site is beta.example",
    status: "unsupported",
    reason: "QUOTE_NOT_IN_SOURCE",
    created_at: "2026-12-10T10:01:10Z",
  },
];

export const REPORT: RunReport = {
  id: "rep1",
  run_id: "r1",
  task_id: "t1",
  title: "Bengaluru AI startups",
  content_markdown: [
    "# Bengaluru AI startups",
    "",
    "| Company | Funding |",
    "|---|---:|",
    "| Acme | 10 million dollars [S1] |",
    "",
    "> Only verified values are listed.",
    "",
    "## Sources",
    "",
    "- [S1] [About Acme](https://acme.example/about)",
  ].join("\n"),
  sources: [{ id: "S1", url: "https://acme.example/about", title: "About Acme" }],
  content_hash: "c".repeat(64),
  prompt_version: "report-v1",
  provider_name: "Writer AI",
  model_identifier: "report-model",
  est_cost_usd: "0.001000",
  created_at: "2026-12-10T10:02:00Z",
};

export function page<T>(items: T[]): Page<T> {
  return { items, total: items.length, page: 1, page_size: 50, pages: items.length ? 1 : 0 };
}

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));

export const errorJson = (status: number, code: string, message: string, details = {}) =>
  json({ error: { code, message, details, request_id: null } }, status);

export function makeMessage(over: Partial<ReportMessage> = {}): ReportMessage {
  return {
    id: "m1",
    run_id: "r1",
    role: "user",
    content_markdown: "Which startup raised the most?",
    cited_numbers: [],
    sources: [],
    model_identifier: null,
    created_at: "2026-12-10T10:05:00Z",
    ...over,
  };
}

export const CHANGES: RunChanges = {
  run_id: "r1",
  previous_run: { id: "r0", finished_at: "2026-12-09T10:00:00Z" },
  counts: {
    new_sources: 1,
    removed_sources: 0,
    changed_sources: 0,
    new_values: 0,
    changed_values: 1,
    removed_values: 0,
  },
  diff: {
    counts: {
      new_sources: 1,
      removed_sources: 0,
      changed_sources: 0,
      new_values: 0,
      changed_values: 1,
      removed_values: 0,
    },
    new_sources: [{ id: "S2", title: "Beta raises" }],
    removed_sources: [],
    changed_sources: [],
    new_values: [],
    changed_values: [
      {
        entity: "Acme",
        field: "total_funding_usd",
        value: "12 million dollars",
        id: "S1",
        previous_value: "10 million dollars",
        previous_id: "P1",
      },
    ],
    removed_values: [],
  },
  summary_markdown: "Acme's funding changed [S1][P1].\n\n- Acme now reports 12 million [S1][P1].",
  model_identifier: "stub-model",
  sources: {
    S1: { url: "https://acme.example/about", title: "About Acme" },
    S2: { url: "https://beta.example/news", title: "Beta raises" },
  },
  previous_sources: { P1: { url: "https://acme.example/about", title: "About Acme" } },
};

export interface FakeState {
  task: ResearchTask;
  run: Run;
  runs: RunSummary[];
  start?: () => Promise<Response>;
  approve?: () => Promise<Response>;
  reviewStarted?: boolean;
  messages: ReportMessage[];
  ask?: (question: string) => Promise<Response>;
  /** GET /runs/r1/changes: a body, or null for 404 NO_PREVIOUS_RUN. */
  changes?: RunChanges | null;
  exportFile?: (format: string) => Promise<Response>;
}

/** An in-memory fake of the runs API, stubbed onto global fetch. */
export function fakeRunsApi(initial: Partial<FakeState> = {}) {
  const state: FakeState = {
    task: APPROVED_TASK,
    run: makeRun(),
    runs: [],
    messages: [],
    ...initial,
  };
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const method = init?.method ?? "GET";
    if (path === "/tasks/t1/runs" && method === "POST") {
      if (state.start) return state.start();
      const run = makeRun({ id: "r2" });
      state.runs = [run, ...state.runs];
      return json(run, 202);
    }
    if (path === "/tasks/t1/runs") return json(page(state.runs));
    if (path === "/tasks/t1/schedule" && method === "PUT") {
      const body = JSON.parse(String(init?.body)) as { interval_minutes: number; max_runs: number | null };
      state.task = {
        ...state.task,
        schedule_interval_minutes: body.interval_minutes,
        max_runs: body.max_runs,
        next_run_at: "2026-12-10T11:00:00Z",
        runs_completed: 0,
      };
      return json(state.task);
    }
    if (path === "/tasks/t1/schedule/pause" && method === "POST") {
      state.task = { ...state.task, schedule_paused_at: "2026-12-10T10:30:00Z" };
      return json(state.task);
    }
    if (path === "/tasks/t1/schedule/resume" && method === "POST") {
      state.task = { ...state.task, schedule_paused_at: null };
      return json(state.task);
    }
    if (path === "/tasks/t1/schedule" && method === "DELETE") {
      state.task = { ...state.task, schedule_interval_minutes: null, next_run_at: null };
      return json(state.task);
    }
    if (path === "/tasks/t1") return json(state.task);
    if (path === "/runs/r1/cancel" && method === "POST") {
      if (state.run.status !== "queued" && state.run.status !== "running")
        return errorJson(409, "RUN_NOT_CANCELLABLE", "This run already finished and can't be cancelled.");
      state.run = { ...state.run, status: "cancelled", finished_at: "2026-12-10T10:01:00Z" };
      return json(state.run);
    }
    if (path === "/runs/r1") return json(state.run);
    if (path === "/runs/r1/sources") return json(page(SOURCES));
    if (path === "/runs/r1/claims") {
      const status = url.searchParams.get("status");
      return json(page(status ? CLAIMS.filter((c) => c.status === status) : CLAIMS));
    }
    if (path === "/research-plans/p1/review-decision" && method === "POST") {
      state.reviewStarted = true;
      return json({ id: "p1", status: "under_review" });
    }
    if (path === "/research-plans/p1/approve" && method === "POST") {
      if (state.approve) return state.approve();
      if (!state.reviewStarted)
        return errorJson(409, "INVALID_PLAN_TRANSITION", "Start the review of this version before approving it.");
      state.task = { ...state.task, status: "approved" };
      return json({ id: "ap1", plan_id: "p1", status: "active" }, 201);
    }
    if (path === "/runs/r1/report/export") {
      const format = url.searchParams.get("format") ?? "";
      if (state.exportFile) return state.exportFile(format);
      if (!state.run.report_id) return errorJson(404, "REPORT_NOT_READY", "This run has no report yet.");
      return Promise.resolve(
        new Response(`file:${format}`, {
          status: 200,
          headers: {
            "Content-Disposition": `attachment; filename="pare-report-x-2026-12-10.${format}"; filename*=UTF-8''pare-report-caf%C3%A9-2026-12-10.${format}`,
          },
        }),
      );
    }
    if (path === "/runs/r1/messages") return json(state.messages);
    if (path === "/runs/r1/changes") {
      return state.changes
        ? json(state.changes)
        : errorJson(404, "NO_PREVIOUS_RUN", "There is no earlier completed run to compare with.");
    }
    if (path === "/runs/r1/ask" && method === "POST") {
      if (state.ask) return state.ask(JSON.parse(String(init?.body)).question as string);
      const question = JSON.parse(String(init?.body)).question as string;
      const n = state.messages.length;
      const q = makeMessage({ id: `m${n + 1}`, role: "user", content_markdown: question });
      const a = makeMessage({
        id: `m${n + 2}`,
        role: "assistant",
        content_markdown: "Acme raised $12M in its Series A [S2].",
        cited_numbers: [2],
        sources: [{ id: "S2", url: "https://beta.example/news", title: "Beta raises" }],
      });
      state.messages = [...state.messages, q, a];
      return json({ question: q, answer: a });
    }
    if (path === "/runs/r1/report")
      return state.run.report_id
        ? json(REPORT)
        : errorJson(404, "REPORT_NOT_READY", "This run has no report yet.");
    return errorJson(404, "NOT_FOUND", `No fake for ${method} ${path}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, state };
}

export function calls(fetchMock: ReturnType<typeof vi.fn>, method: string, pathPart: string) {
  return fetchMock.mock.calls.filter(
    ([input, init]) =>
      ((init as RequestInit | undefined)?.method ?? "GET") === method && String(input).includes(pathPart),
  );
}

/** A controllable stand-in for the browser's EventSource. */
export class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readonly url: string;
  readonly withCredentials: boolean;
  closed = false;
  onopen: ((e: Event) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  private listeners = new Map<string, ((e: MessageEvent<string>) => void)[]>();

  constructor(url: string, init?: EventSourceInit) {
    this.url = url;
    this.withCredentials = !!init?.withCredentials;
    FakeEventSource.instances.push(this);
  }

  addEventListener(type: string, fn: (e: MessageEvent<string>) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }

  close() {
    this.closed = true;
  }

  open() {
    this.onopen?.(new Event("open"));
  }

  emit(type: string, data: unknown) {
    const event = new MessageEvent(type, { data: JSON.stringify(data) });
    for (const fn of this.listeners.get(type) ?? []) fn(event);
  }

  fail() {
    this.onerror?.(new Event("error"));
  }

  static latest(): FakeEventSource {
    const last = FakeEventSource.instances.at(-1);
    if (!last) throw new Error("no EventSource was opened");
    return last;
  }
}

export function installEventSource() {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
}

export function makeWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}
