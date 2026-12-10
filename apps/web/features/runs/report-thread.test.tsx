import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RunView } from "@/features/runs/run-view";
import {
  FINISHED_RUN,
  calls,
  errorJson,
  fakeRunsApi,
  installEventSource,
  makeMessage,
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

function renderFinished(initial: Parameters<typeof fakeRunsApi>[0] = {}) {
  const api = fakeRunsApi({ run: FINISHED_RUN, ...initial });
  render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
  return api;
}

describe("completed run layout", () => {
  it("folds the steps into one line so the report comes first", async () => {
    renderFinished();
    const pill = await screen.findByRole("button", { name: /^Completed in .* · 2 sources · \d+ verified/ });
    expect(pill).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("list", { name: "Run steps" })).toBeNull();
    expect(screen.queryByText("Attempt")).toBeNull();
    expect(await screen.findByRole("article", { name: "Report" })).toBeInTheDocument();

    await userEvent.click(pill);
    expect(pill).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("list", { name: "Run steps" })).toBeInTheDocument();
    expect(screen.getByText("Attempt")).toBeInTheDocument();
    expect(screen.getByText("Trigger")).toBeInTheDocument();
  });

  it("keeps the steps in view while a run is going", async () => {
    fakeRunsApi({ run: makeRun({ status: "running", current_step: "fetch", started_at: "2026-12-10T10:00:01Z" }) });
    render(<RunView taskId="t1" runId="r1" />, { wrapper: makeWrapper() });
    expect(await screen.findByRole("list", { name: "Run steps" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Completed/ })).toBeNull();
    expect(screen.queryByRole("region", { name: "Follow-up questions" })).toBeNull();
  });
});

describe("follow-up questions", () => {
  it("shows the thread and opens a source from an answer's citation", async () => {
    renderFinished({
      messages: [
        makeMessage({ id: "q1", content_markdown: "Who raised the most?" }),
        makeMessage({
          id: "a1",
          role: "assistant",
          content_markdown: "Beta raised the most [S2].",
          cited_numbers: [2],
          sources: [{ id: "S2", url: "https://beta.example/news", title: "Beta" }],
        }),
      ],
    });
    const thread = await screen.findByRole("list", { name: "Conversation" });
    expect(within(thread).getByText("Who raised the most?")).toBeInTheDocument();
    await userEvent.click(within(thread).getByRole("button", { name: "Show source S2" }));
    expect(screen.getByRole("tab", { name: /Sources/ })).toHaveAttribute("aria-selected", "true");
    const sources = await screen.findByRole("list", { name: "Sources" });
    expect(within(sources).getAllByRole("listitem")[1]).toHaveAttribute("data-highlighted", "true");
  });

  it("asks with Enter, shows the question at once, then the cited answer", async () => {
    const { fetchMock } = renderFinished();
    const user = userEvent.setup();
    const box = await screen.findByPlaceholderText("Ask a follow-up question about this report…");
    await user.type(box, "Line one{Shift>}{Enter}{/Shift}line two");
    expect(calls(fetchMock, "POST", "/ask")).toHaveLength(0); // Shift+Enter is a new line
    await user.keyboard("{Enter}");
    const thread = screen.getByRole("list", { name: "Conversation" });
    expect(await within(thread).findByText("Acme raised $12M in its Series A", { exact: false })).toBeInTheDocument();
    const [, init] = calls(fetchMock, "POST", "/runs/r1/ask")[0]!;
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ question: "Line one\nline two" });
    expect((init as RequestInit).headers).toMatchObject({ "X-PARE-CSRF": "1" });
    expect(box).toHaveValue("");
    expect(within(thread).getByRole("button", { name: "Show source S2" })).toBeInTheDocument();
  });

  it("marks an answer that the sources couldn't support", async () => {
    renderFinished({
      messages: [
        makeMessage({ id: "q1" }),
        makeMessage({ id: "a1", role: "assistant", content_markdown: "The sources don't say." }),
      ],
    });
    expect(await screen.findByText("Not found in this run's sources.")).toBeInTheDocument();
  });

  it("keeps the question and explains a rejected answer", async () => {
    renderFinished({
      ask: () => errorJson(422, "ANSWER_REJECTED", "The answer didn't pass PARE's citation check."),
    });
    const user = userEvent.setup();
    const box = await screen.findByPlaceholderText("Ask a follow-up question about this report…");
    await user.type(box, "Who founded Acme?{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("didn't pass PARE's citation check");
    expect(box).toHaveValue("Who founded Acme?");
  });

  it("links to AI Providers when no model can answer", async () => {
    renderFinished({
      ask: () => errorJson(409, "ANSWER_MODEL_NOT_CONFIGURED", "No model is configured to answer."),
    });
    const user = userEvent.setup();
    await user.type(await screen.findByPlaceholderText(/Ask a follow-up/), "Why?{Enter}");
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("link", { name: "Open AI Providers" })).toHaveAttribute("href", "/ai-providers");
  });

  it("does not send an empty question", async () => {
    const { fetchMock } = renderFinished();
    const user = userEvent.setup();
    await user.type(await screen.findByPlaceholderText(/Ask a follow-up/), "   {Enter}");
    expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
    await waitFor(() => expect(calls(fetchMock, "POST", "/ask")).toHaveLength(0));
  });
});
