import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunView } from "@/features/runs/run-view";
import {
  FINISHED_RUN,
  calls,
  fakeRunsApi,
  installEventSource,
  makeWrapper,
} from "@/features/runs/test-fixtures";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

beforeEach(() => {
  installEventSource();
  push.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

function renderFinished() {
  const api = fakeRunsApi({ run: FINISHED_RUN });
  render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
  return api;
}

describe("run results", () => {
  it("opens on the report and jumps to a source from its [Sn] citation", async () => {
    renderFinished();
    const report = await screen.findByRole("article", { name: "Report" });
    expect(screen.getByRole("tab", { name: /Report/ })).toHaveAttribute("aria-selected", "true");
    expect(within(report).getByText(/passed the Citation Guard/)).toBeInTheDocument();

    const [cite] = within(report).getAllByRole("button", { name: "Show source S1" });
    await userEvent.click(cite!);
    expect(screen.getByRole("tab", { name: /Sources/ })).toHaveAttribute("aria-selected", "true");
    const sources = await screen.findByRole("list", { name: "Sources" });
    const s1 = within(sources).getAllByRole("listitem")[0]!;
    expect(s1).toHaveAttribute("id", "source-S1");
    expect(s1).toHaveAttribute("data-highlighted", "true");
    await waitFor(() => expect(document.activeElement).toBe(s1));
    expect(within(sources).getAllByRole("listitem")[1]).toHaveAttribute("data-highlighted", "false");
  });

  it("lists sources without page text, with safe external links", async () => {
    renderFinished();
    await userEvent.click(await screen.findByRole("tab", { name: /Sources/ }));
    const sources = await screen.findByRole("list", { name: "Sources" });
    const items = within(sources).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    const link = within(items[0]!).getByRole("link");
    expect(link).toHaveAttribute("href", "https://acme.example/about");
    expect(link).toHaveAttribute("rel", "noopener noreferrer nofollow");
    expect(within(items[2]!).getByText("Failed")).toBeInTheDocument();
    expect(within(items[2]!).getByText("HTTP_500")).toBeInTheDocument();
  });

  it("filters claims and explains unsupported ones", async () => {
    const { fetchMock } = renderFinished();
    await userEvent.click(await screen.findByRole("tab", { name: /Claims/ }));
    const verified = await screen.findByRole("list", { name: "Claims" });
    expect(within(verified).getAllByRole("listitem")).toHaveLength(1);
    expect(within(verified).getByText("“Acme raised 10 million dollars”", { exact: false })).toBeInTheDocument();
    expect(calls(fetchMock, "GET", "/runs/r1/claims?status=supported")).toHaveLength(1);

    await userEvent.click(screen.getByRole("radio", { name: "Unsupported" }));
    await waitFor(() =>
      expect(calls(fetchMock, "GET", "/runs/r1/claims?status=unsupported")).toHaveLength(1),
    );
    expect(await screen.findByText("The quote was not found on the page")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: "All" }));
    await waitFor(() =>
      expect(within(screen.getByRole("list", { name: "Claims" })).getAllByRole("listitem")).toHaveLength(2),
    );
    // A claim's [Sn] also jumps to its source.
    await userEvent.click(screen.getAllByRole("button", { name: "Show source S2" })[0]!);
    expect(screen.getByRole("tab", { name: /Sources/ })).toHaveAttribute("aria-selected", "true");
  });

  it("starts the run again from a finished run", async () => {
    const { fetchMock } = renderFinished();
    await userEvent.click(await screen.findByRole("button", { name: /Run again/ }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t1/runs/r2"));
    expect(calls(fetchMock, "POST", "/tasks/t1/runs")).toHaveLength(1);
  });

  it("explains why a queued run has no report yet", async () => {
    fakeRunsApi();
    render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
    await userEvent.click(await screen.findByRole("tab", { name: /Report/ }));
    expect(await screen.findByText("The report appears here when the run finishes.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run again/ })).toBeNull();
  });
});
