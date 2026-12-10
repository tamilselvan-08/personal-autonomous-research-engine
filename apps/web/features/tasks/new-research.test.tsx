import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { makeWrapper } from "@/features/runs/test-fixtures";
import { NewResearch, titleFromRequest } from "@/features/tasks/new-research";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }) }));

beforeEach(() => push.mockReset());
afterEach(() => vi.unstubAllGlobals());

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));

function fakeApi() {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname.replace(/^\/api\/v1/, "");
    if (path === "/tasks" && init?.method === "POST") return json({ id: "t9" }, 201);
    if (path === "/projects") return json({ items: [], total: 0, page: 1, page_size: 100 });
    return json({}, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function created(fetchMock: ReturnType<typeof vi.fn>) {
  const call = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === "POST");
  return call ? JSON.parse(String((call[1] as RequestInit).body)) : null;
}

const REQUEST = "Find 20 Bengaluru AI startups with their website and total funding. Prefer official sources.";

describe("New Research", () => {
  it("leads with one prompt box and keeps the rest collapsed", () => {
    fakeApi();
    render(<NewResearch />, { wrapper: makeWrapper() });
    expect(screen.getByRole("heading", { name: "What do you want to research?" })).toBeInTheDocument();
    expect(screen.getByLabelText("Research request")).toHaveFocus();
    const advanced = screen.getByText(/Advanced options/).closest("details") as HTMLDetailsElement;
    expect(advanced.open).toBe(false);
    expect(screen.getByRole("radio", { name: "Run once" })).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByRole("radiogroup", { name: "How often" })).toBeNull();
    expect(screen.getByRole("button", { name: "Create research plan" })).toBeDisabled();
  });

  it("creates the task with a title from the request and asks for a plan", async () => {
    const fetchMock = fakeApi();
    const user = userEvent.setup();
    render(<NewResearch />, { wrapper: makeWrapper() });
    await user.click(screen.getByLabelText("Research request"));
    await user.paste(REQUEST);
    await user.click(screen.getByRole("button", { name: "Create research plan" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t9?plan=1"));
    const body = created(fetchMock);
    expect(body.title).toBe("Find 20 Bengaluru AI startups with their website and total funding");
    expect(body.objective).toBe(REQUEST);
  });

  it("sends with Ctrl+Enter and carries a chosen schedule to the plan", async () => {
    fakeApi();
    const user = userEvent.setup();
    render(<NewResearch />, { wrapper: makeWrapper() });
    await user.click(screen.getByRole("radio", { name: "On a schedule" }));
    const often = screen.getByRole("radiogroup", { name: "How often" });
    await user.click(within(often).getByRole("radio", { name: "Every 6 hours" }));
    await user.click(screen.getByRole("radio", { name: "Keep running" }));
    await user.click(screen.getByLabelText("Research request"));
    await user.paste(REQUEST);
    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(push).toHaveBeenCalledWith("/research/t9?plan=1&every=360&runs=0"));
  });

  it("opens Advanced options when a hint is invalid, and sends hints", async () => {
    const fetchMock = fakeApi();
    const user = userEvent.setup();
    render(<NewResearch />, { wrapper: makeWrapper() });
    await user.click(screen.getByLabelText("Research request"));
    await user.paste(REQUEST);
    const advanced = screen.getByText(/Advanced options/).closest("details") as HTMLDetailsElement;
    await user.click(screen.getByText(/Advanced options/));
    await user.type(screen.getByLabelText(/Target count/), "0");
    await user.click(screen.getByRole("button", { name: "Create research plan" }));
    expect(await screen.findByText(/Target count must be a whole number/)).toBeInTheDocument();
    expect(advanced.open).toBe(true);
    expect(created(fetchMock)).toBeNull();

    await user.clear(screen.getByLabelText(/Target count/));
    await user.type(screen.getByLabelText(/Target count/), "20");
    await user.clear(screen.getByLabelText("Title"));
    await user.type(screen.getByLabelText("Title"), "My title");
    await user.click(screen.getByRole("button", { name: "Create research plan" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    const body = created(fetchMock);
    expect(body.title).toBe("My title");
    expect(body.hints.target_count).toBe(20);
  });

  it("explains a request that is too short", async () => {
    fakeApi();
    const user = userEvent.setup();
    render(<NewResearch />, { wrapper: makeWrapper() });
    await user.type(screen.getByLabelText("Research request"), "AI");
    await user.click(screen.getByRole("button", { name: "Create research plan" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });
});

describe("titleFromRequest", () => {
  it("uses the first sentence, cut at a word", () => {
    expect(titleFromRequest("  Compare vector DBs.  Then rank them. ")).toBe("Compare vector DBs");
    const long = titleFromRequest(`${"Research the history of ".repeat(6)}computing`);
    expect(long.length).toBeLessThanOrEqual(81);
    expect(long.endsWith("…")).toBe(true);
    expect(long).not.toMatch(/\s…$/);
    expect(titleFromRequest("")).toBe("");
  });
});
