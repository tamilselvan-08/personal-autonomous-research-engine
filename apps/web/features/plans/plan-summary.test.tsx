import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PlanSummary } from "@/features/plans/plan-summary";
import { TASK, makePlan } from "@/features/plans/test-fixtures";
import { choiceFromParams } from "@/features/runs/schedule-presets";
import { calls, errorJson, fakeRunsApi, makeWrapper } from "@/features/runs/test-fixtures";
import type { ResearchTask } from "@/types/api";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: vi.fn() }) }));

beforeEach(() => push.mockReset());
afterEach(() => vi.unstubAllGlobals());

const AWAITING: ResearchTask = { ...TASK, status: "awaiting_approval" };
const PLAN = makePlan(1);

function renderSummary(task: ResearchTask = AWAITING, isLatest = true, every: string | null = null) {
  return render(
    <PlanSummary task={task} plan={PLAN} isLatest={isLatest} initialSchedule={choiceFromParams(every, "10")} />,
    { wrapper: makeWrapper() },
  );
}

function order(fetchMock: ReturnType<typeof vi.fn>) {
  return fetchMock.mock.calls
    .filter(([, init]) => ((init as RequestInit | undefined)?.method ?? "GET") !== "GET")
    .map(([input, init]) => `${(init as RequestInit).method} ${new URL(String(input)).pathname.replace("/api/v1", "")}`);
}

describe("Plan Summary Card", () => {
  it("shows the plan at a glance with the technical plan collapsed", async () => {
    fakeRunsApi({ task: AWAITING });
    const user = userEvent.setup();
    renderSummary();
    expect(screen.getByRole("heading", { name: "Plan title v1" })).toBeInTheDocument();
    expect(screen.getByText("Find Bengaluru AI startups and their funding.")).toBeInTheDocument();
    const stats = screen.getByText("Est. time").closest("dl") as HTMLElement;
    expect(within(stats).getByText("Entities")).toBeInTheDocument();
    expect(within(stats).getByText("Fields")).toBeInTheDocument();
    expect(within(stats).getByText("Est. AI cost")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Fields to collect" })).toBeInTheDocument();

    const toggle = screen.getByRole("button", { name: /View full technical plan/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Discover candidates")).toBeNull();
    await user.click(toggle);
    expect(screen.getByText("Discover candidates")).toBeInTheDocument();
  });

  it("approves, starts a run and opens the live view", async () => {
    const { fetchMock } = fakeRunsApi({ task: AWAITING });
    const user = userEvent.setup();
    renderSummary();
    await user.click(screen.getByRole("button", { name: /Approve & Run Now/ }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("At most");
    expect(calls(fetchMock, "POST", "/approve")).toHaveLength(0); // not before confirming
    await user.click(within(dialog).getByRole("button", { name: "Approve & run" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t1/runs/r2"));
    expect(order(fetchMock)).toEqual([
      "POST /research-plans/p1/review-decision",
      "POST /research-plans/p1/approve",
      "POST /tasks/t1/runs",
    ]);
    const [, decide] = calls(fetchMock, "POST", "/review-decision")[0]!;
    expect(JSON.parse(String((decide as RequestInit).body))).toEqual({
      action: "start_review",
      expected_status: "generated",
    });
    const [, init] = calls(fetchMock, "POST", "/approve")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      plan_version: 1,
      content_hash: PLAN.content_hash,
      confirm: true,
    });
  });

  it("approves, sets the schedule, then starts the run", async () => {
    const { fetchMock } = fakeRunsApi({ task: AWAITING });
    const user = userEvent.setup();
    renderSummary(AWAITING, true, "360"); // from New Research: every 6 hours, 10 runs
    expect(screen.getByRole("radio", { name: "Repeat on a schedule" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Every 6 hours" })).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByRole("button", { name: /Approve, run now & repeat/ }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Then every 6 hours, stops after 10 runs");
    await user.click(within(dialog).getByRole("button", { name: "Approve, run & repeat" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t1/runs/r2"));
    expect(order(fetchMock)).toEqual([
      "POST /research-plans/p1/review-decision",
      "POST /research-plans/p1/approve",
      "PUT /tasks/t1/schedule",
      "POST /tasks/t1/runs",
    ]);
    const [, init] = calls(fetchMock, "PUT", "/schedule")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ interval_minutes: 360, max_runs: 10 });
  });

  it("says the plan is approved when only the run fails to start", async () => {
    fakeRunsApi({
      task: AWAITING,
      start: () => errorJson(409, "TASK_NOT_ELIGIBLE", "This task can't be run."),
    });
    const user = userEvent.setup();
    renderSummary();
    await user.click(screen.getByRole("button", { name: /Approve & Run Now/ }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Approve & run" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The plan is approved, but the run couldn't start");
    expect(push).not.toHaveBeenCalled();
  });

  it("links to the review page when approval is refused", async () => {
    fakeRunsApi({
      task: AWAITING,
      approve: () => errorJson(422, "PLAN_VALIDATION_FAILED", "The stored plan does not pass validation."),
    });
    const user = userEvent.setup();
    renderSummary();
    await user.click(screen.getByRole("button", { name: /Approve & Run Now/ }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Approve & run" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("couldn't be approved");
    expect(within(alert).getByRole("link", { name: /Review & edit/ })).toHaveAttribute(
      "href",
      "/research/t1/plans/p1",
    );
  });

  it("does not restart the review of a plan already under review", async () => {
    const { fetchMock } = fakeRunsApi({ task: AWAITING, reviewStarted: true });
    const user = userEvent.setup();
    render(
      <PlanSummary task={AWAITING} plan={{ ...PLAN, status: "under_review" }} isLatest initialSchedule={null} />,
      { wrapper: makeWrapper() },
    );
    await user.click(screen.getByRole("button", { name: /Approve & Run Now/ }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Approve & run" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t1/runs/r2"));
    expect(order(fetchMock)).toEqual(["POST /research-plans/p1/approve", "POST /tasks/t1/runs"]);
  });

  it("offers no approval for an older version or a task not awaiting approval", () => {
    fakeRunsApi();
    const { unmount } = renderSummary(AWAITING, false);
    expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
    expect(screen.getByText(/only the newest can be approved/)).toBeInTheDocument();
    unmount();
    renderSummary({ ...TASK, status: "approved" });
    expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
    expect(screen.getByRole("link", { name: /Open review page/ })).toBeInTheDocument();
  });
});
