import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { toPlanEdit } from "@/features/plans/plan-editor";
import { HistoryPanel, PlanReviewScreen, problemsOf } from "@/features/plans/plan-review";
import { TASK, makePlan, summary } from "@/features/plans/test-fixtures";
import { ApiError } from "@/lib/api-client";
import type { PlanApproval, PlanReview, PlanStatus, PlanVersion, ReviewActionName } from "@/types/api";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const HASH = "a".repeat(64);

function review(status: PlanStatus, actions: ReviewActionName[], extra: Partial<PlanReview> = {}): PlanReview {
  const plan = { ...makePlan(2), status, content_hash: HASH };
  return {
    plan,
    status_changed_at: "2026-11-30T10:00:00Z",
    updated_at: "2026-11-30T10:00:00Z",
    task_title: TASK.title,
    task_objective: TASK.objective,
    task_status: status === "approved" ? "approved" : "awaiting_approval",
    task_hints: { ...TASK.hints, required_fields: ["company_name"] },
    latest_version: 2,
    allowed_actions: actions,
    active_approval: null,
    eligibility: {
      task_id: "t1",
      eligible: false,
      plan_id: null,
      plan_version: null,
      approval_id: null,
      content_hash: null,
      reasons: [{ code: "NO_APPROVED_PLAN", message: "No plan version has been approved." }],
      checked_at: "2026-11-30T10:00:00Z",
    },
    ...extra,
  };
}

const APPROVAL: PlanApproval = {
  id: "ap1",
  plan_id: "p2",
  task_id: "t1",
  plan_version: 2,
  content_hash: HASH,
  status: "active",
  approved_by: "u1",
  approved_by_name: "Smoke Tester",
  approved_at: "2026-11-30T11:00:00Z",
  limits_snapshot: {},
  revoked_at: null,
  revoked_by: null,
  revoked_by_name: null,
  revocation_reason: null,
  superseded_at: null,
};

const versions: PlanVersion[] = [2, 1].map((v) => ({
  ...summary(makePlan(v)),
  status: v === 2 ? "under_review" : "superseded",
  parent_plan_id: v === 2 ? "p1" : null,
  status_changed_at: "2026-11-30T10:00:00Z",
  is_latest: v === 2,
  is_approved: false,
}));

const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));
const apiError = (status: number, code: string, message: string, details: object = {}) =>
  json({ error: { code, message, details, request_id: "r" } }, status);

type Handler = (url: string, init?: RequestInit) => Promise<Response> | undefined;

function fakeApi(state: { review: PlanReview }, handler?: Handler) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const custom = handler?.(url, init);
    if (custom) return custom;
    if (url.endsWith("/research-plans/p2/review") && (init?.method ?? "GET") === "GET") return json(state.review);
    if (url.endsWith("/versions")) return json(versions);
    if (url.includes("/compare")) {
      return json({
        scalars: [],
        data_fields: { added: ["ceo_name"], removed: [], changed: [] },
        suggested_fields: { added: [], removed: [], changed: [] },
        research_questions: { added: [], removed: ["q2"], changed: [] },
        subtasks: { added: [], removed: [], changed: [{ key: "s1", changes: [{ field: "priority", before: "high", after: "low" }] }] },
        source_categories: { added: [], removed: [], changed: [] },
        scope: [],
        verification_strategy: [],
        limits: [{ field: "max_depth", before: 2, after: 1 }],
        risks: [],
        identical: false,
      });
    }
    if (url.endsWith("/approval-history")) return json([{ ...APPROVAL, status: "revoked", revoked_at: "2026-11-30T12:00:00Z", revoked_by_name: "Smoke Tester", revocation_reason: "Scope changed" }]);
    if (url.endsWith("/review-history"))
      return json([
        { id: "e1", action: "plan.approval_revoked", plan_id: "p2", plan_version: 2, actor_name: "Smoke Tester", details: { reason: "Scope changed" }, created_at: "2026-11-30T12:00:00Z" },
        { id: "e2", action: "plan.edited", plan_id: "p2", plan_version: 2, actor_name: "Smoke Tester", details: { change_summary: "Tightened limits" }, created_at: "2026-11-30T10:00:00Z" },
      ]);
    return json({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const calls = (fetchMock: ReturnType<typeof vi.fn>, method: string, suffix: string) =>
  fetchMock.mock.calls.filter(([u, i]) => (i as RequestInit | undefined)?.method === method && String(u).endsWith(suffix));

beforeEach(() => push.mockReset());
afterEach(() => vi.unstubAllGlobals());

describe("PlanReviewScreen", () => {
  it("renders the plan for review with its metadata and only the allowed actions", async () => {
    fakeApi({ review: review("generated", ["start_review", "edit"]) });
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });

    expect(await screen.findByText("Not reviewed")).toBeInTheDocument();
    expect(screen.getByText(TASK.objective)).toBeInTheDocument();
    expect(screen.getByText(HASH.slice(0, 12))).toBeInTheDocument();
    expect(screen.getByText("Find Bengaluru AI startups and their funding.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Start review/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Edit plan/ })).toBeInTheDocument();
    // Not offered until the review is started; loading the page never approves.
    expect(screen.queryByRole("button", { name: /Approve Research Plan/ })).toBeNull();
    expect(screen.getByText("No plan version has been approved.")).toBeInTheDocument();
  });

  it("starts a review with the status the user saw", async () => {
    const fetchMock = fakeApi({ review: review("generated", ["start_review", "edit"]) });
    const user = userEvent.setup();
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });
    await user.click(await screen.findByRole("button", { name: /Start review/ }));
    await waitFor(() => expect(calls(fetchMock, "POST", "/review-decision")).toHaveLength(1));
    const [, init] = calls(fetchMock, "POST", "/review-decision")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      action: "start_review",
      expected_status: "generated",
      comment: null,
    });
  });

  it("asks for confirmation with a summary before approving the exact version", async () => {
    const state = { review: review("under_review", ["approve", "request_changes", "reject", "edit"]) };
    const fetchMock = fakeApi(state, (url, init) =>
      init?.method === "POST" && url.endsWith("/approve") ? json(APPROVAL, 201) : undefined,
    );
    const user = userEvent.setup();
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });

    await user.click(await screen.findByRole("button", { name: /Approve Research Plan/ }));
    const dialog = await screen.findByRole("dialog");
    const summaryBox = within(dialog).getByLabelText("Approval summary");
    expect(summaryBox).toHaveTextContent(TASK.title);
    expect(summaryBox).toHaveTextContent("Version 2");
    expect(summaryBox).toHaveTextContent("Research questions1");
    expect(summaryBox).toHaveTextContent("Subtasks1");
    expect(summaryBox).toHaveTextContent("Target entities25");
    expect(summaryBox).toHaveTextContent("2 independent sources");
    expect(calls(fetchMock, "POST", "/approve")).toHaveLength(0); // nothing until confirmed

    await user.click(within(dialog).getByRole("button", { name: "Approve version 2" }));
    await waitFor(() => expect(calls(fetchMock, "POST", "/approve")).toHaveLength(1));
    const [, init] = calls(fetchMock, "POST", "/approve")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      plan_version: 2,
      content_hash: HASH,
      comment: undefined,
      confirm: true,
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("shows why an approval failed and keeps the dialog open", async () => {
    fakeApi({ review: review("under_review", ["approve", "edit"]) }, (url, init) =>
      init?.method === "POST" && url.endsWith("/approve")
        ? apiError(409, "PLAN_CHANGED_SINCE_VIEWED", "The plan changed since you reviewed it.")
        : undefined,
    );
    const user = userEvent.setup();
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });
    await user.click(await screen.findByRole("button", { name: /Approve Research Plan/ }));
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Approve version 2" }));
    expect(await within(screen.getByRole("dialog")).findByRole("alert")).toHaveTextContent(
      "The plan changed since you reviewed it.",
    );
  });

  it("confirms revocation with an optional reason", async () => {
    const fetchMock = fakeApi(
      { review: review("approved", ["revoke_approval", "edit"], { active_approval: APPROVAL }) },
      (url, init) => (init?.method === "POST" && url.endsWith("/revoke-approval") ? json({ ...APPROVAL, status: "revoked" }) : undefined),
    );
    const user = userEvent.setup();
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });
    expect(await screen.findByText("Approved")).toBeInTheDocument();
    expect(screen.getByText(/withdraws this approval/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Revoke approval/ }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("The approval record is kept");
    await user.type(within(dialog).getByLabelText(/Reason/), "Scope changed");
    await user.click(within(dialog).getByRole("button", { name: "Revoke approval" }));
    await waitFor(() => expect(calls(fetchMock, "POST", "/revoke-approval")).toHaveLength(1));
    const [, init] = calls(fetchMock, "POST", "/revoke-approval")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      approval_id: "ap1",
      reason: "Scope changed",
      confirm: true,
    });
  });

  it("edits the plan and saves it as a new version", async () => {
    const fetchMock = fakeApi({ review: review("under_review", ["approve", "edit"]) }, (url, init) =>
      init?.method === "PUT" ? json({ ...makePlan(3), id: "p3" }, 201) : undefined,
    );
    const user = userEvent.setup();
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });
    await user.click(await screen.findByRole("button", { name: /Edit plan/ }));

    const form = screen.getByRole("form", { name: "Edit research plan" });
    expect(form).toHaveTextContent("Saving creates a new version");
    // The task requires company_name: it can't be renamed or removed.
    expect(within(form).getByRole("button", { name: "Remove company_name" })).toBeDisabled();
    const title = within(form).getByLabelText("Research title");
    await user.clear(title);
    await user.type(title, "Reviewed plan");
    await user.click(within(form).getByRole("button", { name: "Save as new version" }));

    await waitFor(() => expect(calls(fetchMock, "PUT", "/research-plans/p2/review")).toHaveLength(1));
    const body = JSON.parse(String((calls(fetchMock, "PUT", "/review")[0]![1] as RequestInit).body));
    expect(body.base_content_hash).toBe(HASH);
    expect(body.plan.title).toBe("Reviewed plan");
    expect(body.plan).not.toHaveProperty("estimates");
    expect(body.plan.data_fields[0]).not.toHaveProperty("user_requested");
    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t1/plans/p3"));
    // Types a whole plan title; needs more than the 5 s default when the full suite runs in parallel.
  }, 20_000);

  it("shows validation problems from the server", async () => {
    fakeApi({ review: review("under_review", ["edit"]) }, (_url, init) =>
      init?.method === "PUT"
        ? apiError(422, "PLAN_VALIDATION_FAILED", "The edited plan has problems.", {
            problems: ["duplicate subtask_id: s1", "limits.max_execution_minutes = 500 is above the task's hard limit of 120"],
          })
        : undefined,
    );
    const user = userEvent.setup();
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });
    await user.click(await screen.findByRole("button", { name: /Edit plan/ }));
    await user.click(screen.getByRole("button", { name: "Save as new version" }));
    const alert = await screen.findByText(/can.t be saved yet/);
    const box = alert.closest('[role="alert"]') as HTMLElement;
    expect(box).toHaveTextContent("duplicate subtask_id: s1");
    expect(box).toHaveTextContent("above the task's hard limit");
    expect(push).not.toHaveBeenCalled();
  });

  it("compares two versions", async () => {
    fakeApi({ review: review("under_review", ["edit"]) });
    const user = userEvent.setup();
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });
    await user.click(await screen.findByRole("tab", { name: /Compare versions/ }));
    expect(await screen.findByText("+ ceo_name")).toBeInTheDocument();
    expect(screen.getByText("− q2")).toBeInTheDocument();
    expect(screen.getByText(/Changes from version 1 to version 2/)).toBeInTheDocument();
    const limits = screen.getByRole("region", { name: "Research limits" });
    expect(within(limits).getByLabelText("Before")).toHaveTextContent("2");
    expect(within(limits).getByLabelText("After")).toHaveTextContent("1");
  });

  it("marks an earlier version as read-only history", async () => {
    const old = review("superseded", []);
    old.plan = { ...old.plan, version: 1, is_latest: false };
    fakeApi({ review: old });
    render(<PlanReviewScreen taskId="t1" planId="p2" />, { wrapper });
    expect(await screen.findByText(/an earlier version/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open latest \(version 2\)/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit plan/ })).toBeNull();
  });
});

describe("HistoryPanel", () => {
  it("shows approval and review history", async () => {
    fakeApi({ review: review("approval_revoked", []) });
    render(<HistoryPanel planId="p2" />, { wrapper });
    const approvals = await screen.findByRole("region", { name: "Approval history" });
    expect(await within(approvals).findByText("revoked")).toBeInTheDocument();
    expect(approvals).toHaveTextContent("Scope changed");
    const events = screen.getByRole("region", { name: "Review history" });
    expect(await within(events).findByText("Approval revoked")).toBeInTheDocument();
    expect(events).toHaveTextContent("Tightened limits");
  });
});

describe("helpers", () => {
  it("strips derived parts when preparing a plan for editing", () => {
    const edit = toPlanEdit(makePlan(1).content);
    expect(edit).not.toHaveProperty("estimates");
    expect(edit).not.toHaveProperty("limit_sources");
    expect(edit.data_fields[0]).not.toHaveProperty("user_requested");
  });

  it("collects validation problems from API errors", () => {
    expect(problemsOf(new ApiError(422, "PLAN_VALIDATION_FAILED", "x", { problems: ["a", "b"] }))).toEqual(["a", "b"]);
    expect(
      problemsOf(new ApiError(422, "VALIDATION_ERROR", "x", { fields: [{ loc: ["body", "plan", "title"], msg: "too long", type: "x" }] })),
    ).toEqual(["plan › title: too long"]);
    expect(problemsOf(new Error("x"))).toEqual([]);
  });
});
