import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunControls } from "@/features/runs/run-controls";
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
  it("offers presets instead of minutes", () => {
    fakeRunsApi();
    renderControls();
    const often = screen.getByRole("radiogroup", { name: "How often" });
    expect(within(often).getAllByRole("radio").map((r) => r.textContent)).toEqual([
      "Every hour",
      "Every 6 hours",
      "Daily",
      "Weekly",
      "Custom",
    ]);
    expect(within(often).getByRole("radio", { name: "Daily" })).toHaveAttribute("aria-checked", "true");
    const runs = screen.getByRole("radiogroup", { name: "How many runs" });
    expect(within(runs).getAllByRole("radio").map((r) => r.textContent)).toEqual([
      "10 runs",
      "30 runs",
      "Keep running",
      "Custom",
    ]);
    expect(screen.queryByLabelText(/minutes\)/)).toBeNull(); // no "Run every (minutes)" field
  });

  it("does not send an invalid custom schedule", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls();
    const often = screen.getByRole("radiogroup", { name: "How often" });
    await userEvent.click(within(often).getByRole("radio", { name: "Custom" }));
    const amount = screen.getByLabelText("Repeat every");
    await userEvent.clear(amount);
    await userEvent.type(amount, "10");
    await userEvent.selectOptions(screen.getByLabelText("Unit"), "minutes");
    const runGroup = screen.getByRole("radiogroup", { name: "How many runs" });
    await userEvent.click(within(runGroup).getByRole("radio", { name: "Custom" }));
    const runs = screen.getByLabelText("Number of runs");
    await userEvent.clear(runs);
    await userEvent.type(runs, "0");
    await userEvent.click(screen.getByRole("button", { name: "Save schedule" }));
    expect(screen.getByText("Runs can be at most every 15 minutes.")).toBeInTheDocument();
    expect(screen.getByText("Enter 1 or more.")).toBeInTheDocument();
    expect(calls(fetchMock, "PUT", "/schedule")).toHaveLength(0);
  });

  it("saves a preset schedule with the right body", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls();
    await userEvent.click(screen.getByRole("radio", { name: "Every 6 hours" }));
    await userEvent.click(screen.getByRole("radio", { name: "Keep running" }));
    await userEvent.click(screen.getByRole("button", { name: "Save schedule" }));
    await waitFor(() => expect(calls(fetchMock, "PUT", "/tasks/t1/schedule")).toHaveLength(1));
    const [, init] = calls(fetchMock, "PUT", "/tasks/t1/schedule")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      interval_minutes: 360,
      max_runs: null,
    });
  });

  it("saves a custom schedule in hours", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls();
    const often = screen.getByRole("radiogroup", { name: "How often" });
    await userEvent.click(within(often).getByRole("radio", { name: "Custom" }));
    const amount = screen.getByLabelText("Repeat every");
    await userEvent.clear(amount);
    await userEvent.type(amount, "3");
    await userEvent.click(screen.getByRole("radio", { name: "30 runs" }));
    await userEvent.click(screen.getByRole("button", { name: "Save schedule" }));
    await waitFor(() => expect(calls(fetchMock, "PUT", "/tasks/t1/schedule")).toHaveLength(1));
    const [, init] = calls(fetchMock, "PUT", "/tasks/t1/schedule")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({
      interval_minutes: 180,
      max_runs: 30,
    });
  });

  it("shows the active schedule in words and stops it after confirmation", async () => {
    const { fetchMock } = fakeRunsApi();
    renderControls({
      ...APPROVED_TASK,
      schedule_interval_minutes: 60,
      next_run_at: "2026-12-10T11:00:00Z",
      max_runs: 3,
      runs_completed: 1,
    });
    expect(screen.getByText(/Every hour · next run/)).toHaveTextContent("1 of 3 runs");
    await userEvent.click(screen.getByRole("button", { name: "Stop schedule" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(calls(fetchMock, "DELETE", "/schedule")).toHaveLength(0); // not before confirming
    await userEvent.click(within(dialog).getByRole("button", { name: "Stop schedule" }));
    await waitFor(() => expect(calls(fetchMock, "DELETE", "/tasks/t1/schedule")).toHaveLength(1));
  });

  it("pauses and resumes a schedule without changing it", async () => {
    const { fetchMock } = fakeRunsApi();
    const scheduled = {
      ...APPROVED_TASK,
      schedule_interval_minutes: 360,
      next_run_at: "2026-12-10T11:00:00Z",
      max_runs: 10,
      runs_completed: 2,
    };
    const { unmount } = renderControls(scheduled);
    await userEvent.click(screen.getByRole("button", { name: "Pause" }));
    await waitFor(() => expect(calls(fetchMock, "POST", "/tasks/t1/schedule/pause")).toHaveLength(1));
    expect(calls(fetchMock, "PUT", "/schedule")).toHaveLength(0);
    unmount();

    renderControls({ ...scheduled, schedule_paused_at: "2026-12-10T10:30:00Z" });
    expect(screen.getByText("Paused", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByText(/Paused · runs every 6 hours when resumed/)).toHaveTextContent("2 of 10 runs");
    const resume = screen.getByRole("button", { name: "Resume" });
    expect(resume).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(resume);
    await waitFor(() =>
      expect(calls(fetchMock, "POST", "/tasks/t1/schedule/resume")).toHaveLength(1),
    );
  });

  it("opens an existing schedule on its preset", async () => {
    fakeRunsApi();
    renderControls({
      ...APPROVED_TASK,
      schedule_interval_minutes: 1440,
      next_run_at: "2026-12-10T11:00:00Z",
      max_runs: null,
    });
    expect(screen.getByText(/Daily · next run/)).toHaveTextContent("keeps running");
    await userEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByRole("radio", { name: "Daily" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Keep running" })).toHaveAttribute("aria-checked", "true");
  });

  it("asks for an approved plan before scheduling a draft", () => {
    fakeRunsApi();
    renderControls({ ...APPROVED_TASK, status: "draft" });
    expect(screen.getByText("Approve a research plan to run this task on a schedule.")).toBeInTheDocument();
    expect(screen.queryByRole("radiogroup", { name: "How often" })).toBeNull();
  });
});
