import { act, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { MAX_STREAM_ERRORS } from "@/features/runs/hooks";
import { RunView } from "@/features/runs/run-view";
import {
  FINISHED_RUN,
  FakeEventSource,
  fakeRunsApi,
  installEventSource,
  makeRun,
  makeWrapper,
} from "@/features/runs/test-fixtures";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

beforeEach(() => installEventSource());
afterEach(() => vi.unstubAllGlobals());

function renderView() {
  return render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
}

/** Wait for the run to load (its step list renders). */
async function steps() {
  return screen.findByRole("list", { name: "Run steps" });
}

function stepStates(): string[] {
  const list = screen.getByRole("list", { name: "Run steps" });
  return within(list)
    .getAllByRole("listitem")
    .map((li) => li.getAttribute("data-state") ?? "");
}

describe("live run status over SSE", () => {
  it("opens the stream with credentials and shows each snapshot's steps", async () => {
    fakeRunsApi();
    renderView();
    await steps();
    const es = FakeEventSource.latest();
    expect(es.url).toMatch(/\/api\/v1\/runs\/r1\/events$/);
    expect(es.withCredentials).toBe(true);
    expect(stepStates()).toEqual(["pending", "pending", "pending", "pending", "pending", "pending"]);

    act(() => {
      es.open();
      es.emit(
        "run",
        makeRun({
          status: "running",
          attempt: 1,
          current_step: "extract",
          completed_steps: ["search", "fetch"],
          started_at: "2026-12-10T10:00:01Z",
        }),
      );
    });
    expect(stepStates()).toEqual(["done", "done", "current", "pending", "pending", "pending"]);
    expect(screen.getByText("Live")).toBeInTheDocument();
    expect(screen.getByText("Running: Extract")).toBeInTheDocument(); // aria-live announcement
    expect(screen.getByText("1 of 3")).toBeInTheDocument();
  });

  it("closes the stream on a terminal status and loads the report", async () => {
    const { state } = fakeRunsApi();
    renderView();
    await steps();
    const es = FakeEventSource.latest();
    state.run = FINISHED_RUN;
    act(() => es.emit("run", FINISHED_RUN));
    expect(es.closed).toBe(true);
    // The finished run folds its steps into one line, and the report comes first.
    const pill = screen.getByRole("button", { name: /^Completed in .* · \d+ sources?/ });
    expect(pill).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list", { name: "Run steps" })).toBeNull();
    const report = await screen.findByRole("article", { name: "Report" });
    expect(within(report).getByRole("heading", { level: 2, name: "Bengaluru AI startups" })).toBeInTheDocument();
    expect(within(report).getByRole("table")).toBeInTheDocument();
    act(() => pill.click());
    expect(stepStates().every((s) => s === "done")).toBe(true);
    expect(screen.getByText("Finished")).toBeInTheDocument();
  });

  it("shows a failed step and the plain-language error", async () => {
    fakeRunsApi();
    renderView();
    await steps();
    act(() =>
      FakeEventSource.latest().emit(
        "run",
        makeRun({
          status: "failed",
          attempt: 1,
          current_step: "format",
          completed_steps: ["search", "fetch", "extract"],
          error_code: "REPORT_REJECTED",
          finished_at: "2026-12-10T10:02:00Z",
        }),
      ),
    );
    expect(stepStates()).toEqual(["done", "done", "done", "failed", "pending", "pending"]);
    expect(screen.getAllByText(/Citation Guard rejected it/).length).toBeGreaterThan(0);
  });

  it("closes the stream when the page unmounts", async () => {
    fakeRunsApi();
    const { unmount } = renderView();
    await steps();
    const es = FakeEventSource.latest();
    unmount();
    expect(es.closed).toBe(true);
  });

  it("reconnects after the server's time limit", async () => {
    fakeRunsApi();
    renderView();
    await steps();
    const first = FakeEventSource.latest();
    act(() => first.emit("timeout", { reconnect: true }));
    expect(first.closed).toBe(true);
    expect(FakeEventSource.instances).toHaveLength(2);
    expect(FakeEventSource.latest().closed).toBe(false);
  });

  it("falls back to polling after repeated errors", async () => {
    const { fetchMock } = fakeRunsApi();
    renderView();
    await steps();
    const es = FakeEventSource.latest();
    act(() => es.fail());
    expect(screen.getByText("Reconnecting…")).toBeInTheDocument();
    act(() => {
      for (let i = 1; i < MAX_STREAM_ERRORS; i++) es.fail();
    });
    expect(es.closed).toBe(true);
    expect(screen.getByText("Updating every few seconds")).toBeInTheDocument();
    expect(FakeEventSource.instances).toHaveLength(1); // no new stream
    // The run query now polls the REST endpoint.
    const before = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/runs/r1")).length;
    await waitFor(
      () =>
        expect(fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/runs/r1")).length).toBeGreaterThan(
          before,
        ),
      { timeout: 7000 },
    );
  }, 10_000);
});
