import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunView } from "@/features/runs/run-view";
import {
  CHANGES,
  FINISHED_RUN,
  fakeRunsApi,
  installEventSource,
  makeRun,
  makeWrapper,
} from "@/features/runs/test-fixtures";
import type { RunSummary } from "@/types/api";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

beforeEach(() => {
  installEventSource();
  push.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

const summary = (id: string, started: string): RunSummary => ({
  ...makeRun({ id, status: "completed", started_at: started }),
});

describe("Changes since previous run", () => {
  it("shows counts and the cited summary; [S] opens Sources, [P] links to the earlier run", async () => {
    fakeRunsApi({ run: FINISHED_RUN, changes: CHANGES });
    render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
    const card = await screen.findByRole("region", { name: "Changes since previous run" });
    const counts = within(card).getByRole("list", { name: "Change counts" });
    expect(within(counts).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "+1 source",
      "1 value changed",
    ]);
    expect(within(card).getByText(/funding changed/)).toBeInTheDocument();
    const [previous] = within(card).getAllByRole("link", { name: "Show source P1 of the previous run" });
    expect(previous).toHaveAttribute("href", "/research/t1/runs/r0?tab=sources&source=S1");

    await userEvent.click(within(card).getByRole("button", { name: "Show all changes" }));
    expect(within(card).getByRole("region", { name: "Changed values" })).toHaveTextContent(
      "Acme · total_funding_usd: 10 million dollars P1 → 12 million dollars S1",
    );

    await userEvent.click(within(card).getAllByRole("button", { name: "Show source S1" })[0]!);
    expect(screen.getByRole("tab", { name: /Sources/ })).toHaveAttribute("aria-selected", "true");
  });

  it("lists the changes itself when there is no AI summary", async () => {
    fakeRunsApi({ run: FINISHED_RUN, changes: { ...CHANGES, summary_markdown: null } });
    render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
    const card = await screen.findByRole("region", { name: "Changes since previous run" });
    expect(within(card).getByRole("region", { name: "New sources" })).toHaveTextContent("Beta raises");
    expect(within(card).queryByRole("button", { name: "Show all changes" })).toBeNull();
  });

  it("is hidden for a first run", async () => {
    fakeRunsApi({ run: FINISHED_RUN, changes: null });
    render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
    await screen.findByRole("article", { name: "Report" });
    expect(screen.queryByRole("region", { name: "Changes since previous run" })).toBeNull();
  });

  it("opens a tab and highlights a source from the link's query", async () => {
    fakeRunsApi({ run: FINISHED_RUN });
    render(<RunView taskId="t1" runId="r1" initialTab="sources" initialSource="S2" />, {
      wrapper: makeWrapper(),
    });
    const sources = await screen.findByRole("list", { name: "Sources" });
    expect(within(sources).getAllByRole("listitem")[1]).toHaveAttribute("data-highlighted", "true");
  });
});

describe("Run history switcher", () => {
  it("numbers the runs and steps to older and newer ones", async () => {
    fakeRunsApi({
      run: FINISHED_RUN,
      runs: [
        summary("r2", "2026-12-10T12:00:00Z"),
        summary("r1", "2026-12-10T10:00:00Z"),
        summary("r0", "2026-12-09T10:00:00Z"),
      ],
    });
    render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
    const nav = await screen.findByRole("navigation", { name: "Run history" });
    expect(within(nav).getByRole("link", { name: "Previous run" })).toHaveAttribute(
      "href",
      "/research/t1/runs/r0",
    );
    expect(within(nav).getByRole("link", { name: "Next run" })).toHaveAttribute(
      "href",
      "/research/t1/runs/r2",
    );
    await userEvent.click(within(nav).getByRole("button", { name: /^Run 2 of 3/ }));
    const items = await screen.findAllByRole("menuitem");
    expect(items.map((i) => i.getAttribute("href"))).toEqual([
      "/research/t1/runs/r2",
      "/research/t1/runs/r1",
      "/research/t1/runs/r0",
    ]);
    expect(items[1]).toHaveAttribute("aria-current", "page");
  });

  it("is hidden when the task has a single run", async () => {
    fakeRunsApi({ run: FINISHED_RUN, runs: [summary("r1", "2026-12-10T10:00:00Z")] });
    render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
    await screen.findByRole("article", { name: "Report" });
    expect(screen.queryByRole("navigation", { name: "Run history" })).toBeNull();
  });
});
