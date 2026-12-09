import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunControls, validateSchedule } from "@/features/runs/run-controls";
import {
  APPROVED_TASK,
  FINISHED_RUN,
  calls,
  errorJson,
  fakeRunsApi,
  makeWrapper,
} from "@/features/runs/test-fixtures";
import type { ResearchTask } from "@/types/api";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

beforeEach(() => push.mockReset());
afterEach(() => vi.unstubAllGlobals());

function renderControls(task: ResearchTask = APPROVED_TASK) {
  return render(<RunControls task={task} />, { wrapper: makeWrapper() });
}

describe("Run now", () => {
  it("starts a run and opens its live view", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls();
    expect(await screen.findByText("No runs yet.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Run now/ }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t1/runs/r2"));
    const [post] = calls(fetchMock, "POST", "/tasks/t1/runs");
    expect((post![1] as RequestInit).headers).toMatchObject({ "X-PARE-CSRF": "1" });
  });

  it("shows why the task can't run", async () => {
    fakeRunsApi({
      start: () =>
        errorJson(409, "TASK_NOT_ELIGIBLE", "This task can't be run.", {
          reasons: [{ code: "AI_NOT_CONFIGURED", message: "No AI model is configured." }],
        }),
    });
    renderControls();
    await userEvent.click(await screen.findByRole("button", { name: /Run now/ }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("This task can't run yet:");
    expect(alert).toHaveTextContent("No AI model is configured.");
    expect(push).not.toHaveBeenCalled();
  });

  it("links to the active run when one is already running", async () => {
    fakeRunsApi({
      runs: [{ ...FINISHED_RUN, status: "running", report_id: null }],
      start: () => errorJson(409, "RUN_ALREADY_ACTIVE", "This task already has a run."),
    });
    renderControls({ ...APPROVED_TASK, status: "completed" });
    await userEvent.click(await screen.findByRole("button", { name: /Run now/ }));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("link", { name: "Open the active run" })).toHaveAttribute(
      "href",
      "/research/t1/runs/r1",
    );
  });

  it.each([
    ["running", "A run is already in progress."],
    ["queued", "A run is already in progress."],
    ["draft", "Approve a research plan before running this task."],
    ["awaiting_approval", "Approve a research plan before running this task."],
  ] as const)("is disabled while the task is %s", async (status, hint) => {
    fakeRunsApi();
    renderControls({ ...APPROVED_TASK, status });
    expect(screen.getByRole("button", { name: /Run now/ })).toBeDisabled();
    expect(screen.getByText(hint)).toBeInTheDocument();
  });

  it("lists recent runs with links to each", async () => {
    fakeRunsApi({ runs: [FINISHED_RUN] });
    renderControls();
    const list = await screen.findByRole("list", { name: "Recent runs" });
    expect(within(list).getByText("Completed")).toBeInTheDocument();
    expect(within(list).getByText("Report")).toBeInTheDocument();
    expect(within(list).getByRole("link", { name: "View" })).toHaveAttribute(
      "href",
      "/research/t1/runs/r1",
    );
  });
});

describe("Schedule", () => {
  it("validates like the API", () => {
    expect(validateSchedule({ interval: "60", maxRuns: "" })).toEqual({});
    expect(validateSchedule({ interval: "14", maxRuns: "" }).interval_minutes).toMatch(/15 minutes/);
    expect(validateSchedule({ interval: "", maxRuns: "" }).interval_minutes).toBeDefined();
    expect(validateSchedule({ interval: "30.5", maxRuns: "" }).interval_minutes).toBeDefined();
    expect(validateSchedule({ interval: "60", maxRuns: "0" }).max_runs).toBeDefined();
    expect(validateSchedule({ interval: "60", maxRuns: "3" })).toEqual({});
  });

  it("does not send an invalid schedule", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls();
    const interval = screen.getByLabelText(/Run every/);
    await userEvent.clear(interval);
    await userEvent.type(interval, "10");
    await userEvent.type(screen.getByLabelText(/Stop after/), "0");
    await userEvent.click(screen.getByRole("button", { name: "Save schedule" }));
    expect(screen.getByText("Runs can be at most every 15 minutes.")).toBeInTheDocument();
    expect(screen.getByText("Enter 1 or more, or leave empty.")).toBeInTheDocument();
    expect(calls(fetchMock, "PUT", "/schedule")).toHaveLength(0);
  });

  it("saves a schedule with the right body", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls();
    const interval = screen.getByLabelText(/Run every/);
    await userEvent.clear(interval);
    await userEvent.type(interval, "90");
    await userEvent.type(screen.getByLabelText(/Stop after/), "3");
    await userEvent.click(screen.getByRole("button", { name: "Save schedule" }));
    await waitFor(() => expect(calls(fetchMock, "PUT", "/tasks/t1/schedule")).toHaveLength(1));
    const [, init] = calls(fetchMock, "PUT", "/tasks/t1/schedule")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      interval_minutes: 90,
      max_runs: 3,
    });
  });

  it("shows the active schedule and stops it after confirmation", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls({
      ...APPROVED_TASK,
      schedule_interval_minutes: 60,
      next_run_at: "2026-12-10T11:00:00Z",
      max_runs: 3,
      runs_completed: 1,
    });
    expect(screen.getByText(/Every 60 min/)).toHaveTextContent("1 of 3 runs");
    await userEvent.click(screen.getByRole("button", { name: "Stop schedule" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(calls(fetchMock, "DELETE", "/schedule")).toHaveLength(0); // not before confirming
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop schedule" }));
    await waitFor(() => expect(calls(fetchMock, "DELETE", "/tasks/t1/schedule")).toHaveLength(1));
  });

  it("asks for an approved plan before scheduling a draft", () => {
    fakeRunsApi();
    renderControls({ ...APPROVED_TASK, status: "draft" });
    expect(screen.getByText("Approve a research plan to run this task on a schedule.")).toBeInTheDocument();
    expect(screen.queryByLabelText(/Run every/)).toBeNull();
  });
});
