import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunControls } from "@/features/runs/run-controls";
import { stepState } from "@/features/runs/run-progress";
import { RunView } from "@/features/runs/run-view";
import {
  APPROVED_TASK,
  FINISHED_RUN,
  FakeEventSource,
  calls,
  fakeRunsApi,
  installEventSource,
  makeRun,
  makeWrapper,
} from "@/features/runs/test-fixtures";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

beforeEach(() => {
  installEventSource();
  push.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

const RUNNING = makeRun({
  status: "running",
  attempt: 1,
  current_step: "search",
  completed_steps: ["search"],
  started_at: "2026-12-10T10:00:01Z",
});

function renderView() {
  return render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
}

function stepStates(): string[] {
  const list = screen.getByRole("list", { name: "Run steps" });
  return within(list)
    .getAllByRole("listitem")
    .map((li) => li.getAttribute("data-state") ?? "");
}

describe("Cancel run", () => {
  it("asks first, then cancels a running run and shows where it stopped", async () => {
    const { fetchMock } = fakeRunsApi({ run: RUNNING });
    renderView();
    await userEvent.click(await screen.findByRole("button", { name: /Cancel run/ }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("Pages already read are kept; no report is written.");
    expect(calls(fetchMock, "POST", "/runs/r1/cancel")).toHaveLength(0); // not before confirming

    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel run" }));
    await waitFor(() => expect(calls(fetchMock, "POST", "/runs/r1/cancel")).toHaveLength(1));
    const [, init] = calls(fetchMock, "POST", "/runs/r1/cancel")[0]!;
    expect((init as RequestInit).headers).toMatchObject({ "X-PARE-CSRF": "1" });

    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(await screen.findByText("Cancelled")).toBeInTheDocument();
    // Search had finished; it stopped while reading pages.
    expect(stepStates()).toEqual(["done", "cancelled", "pending", "pending", "pending", "pending"]);
    expect(screen.getByText(/Cancelled by you\. Pages read before that are kept/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Cancel run/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Run again/ })).toBeInTheDocument();
  });

  it("the live stream's cancelled snapshot also ends the run view", async () => {
    fakeRunsApi({ run: RUNNING });
    renderView();
    await screen.findByRole("button", { name: /Cancel run/ });
    const es = FakeEventSource.latest();
    act(() => es.emit("run", { ...RUNNING, status: "cancelled", finished_at: "2026-12-10T10:01:00Z" }));
    expect(es.closed).toBe(true);
    expect(screen.queryByRole("button", { name: /Cancel run/ })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: /Report/ }));
    expect(screen.getByText("This run was cancelled, so no report was written.")).toBeInTheDocument();
  });

  it("explains when the run had already finished", async () => {
    const { state } = fakeRunsApi({ run: RUNNING });
    renderView();
    await userEvent.click(await screen.findByRole("button", { name: /Cancel run/ }));
    state.run = { ...FINISHED_RUN }; // it finished while the dialog was open
    const dialog = await screen.findByRole("alertdialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel run" }));
    expect(
      await within(dialog).findByText("This run already finished, so there is nothing to cancel."),
    ).toBeInTheDocument();
  });

  it("mentions the schedule when the task has one", async () => {
    fakeRunsApi({ run: RUNNING, task: { ...APPROVED_TASK, schedule_interval_minutes: 60 } });
    renderView();
    await screen.findByText(/Run · /);
    await userEvent.click(screen.getByRole("button", { name: /Cancel run/ }));
    expect(await screen.findByRole("alertdialog")).toHaveTextContent("schedule keeps running");
  });

  it("is offered for a queued run but not a finished one", async () => {
    fakeRunsApi();
    const { unmount } = renderView();
    expect(await screen.findByRole("button", { name: /Cancel run/ })).toBeInTheDocument();
    unmount();
    fakeRunsApi({ run: FINISHED_RUN });
    renderView();
    await screen.findByRole("button", { name: /Run again/ });
    expect(screen.queryByRole("button", { name: /Cancel run/ })).toBeNull();
  });
});

describe("cancelled runs and tasks", () => {
  it("marks no step when the run was cancelled before it started", () => {
    const run = makeRun({ status: "cancelled", finished_at: "2026-12-10T10:00:05Z" });
    expect(stepState(run, "search")).toBe("pending");
    const started = { ...RUNNING, status: "cancelled" as const, completed_steps: ["search", "fetch"] };
    expect(stepState(started, "extract")).toBe("cancelled");
    expect(stepState(started, "format")).toBe("pending");
  });

  it("lets a task whose run was cancelled run again", () => {
    fakeRunsApi();
    render(<RunControls task={{ ...APPROVED_TASK, status: "cancelled" }} />, {
      wrapper: makeWrapper(),
    });
    expect(screen.getByRole("button", { name: /Run now/ })).toBeEnabled();
  });
});
