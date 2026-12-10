import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode, type ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PlanPanel } from "@/features/plans/plan-panel";
import { formatRange } from "@/features/plans/plan-view";
import { TASK, makePlan, summary } from "@/features/plans/test-fixtures";
import type { ResearchPlan } from "@/types/api";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: vi.fn() }) }));

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));

/** An in-memory fake of the plan API. */
function fakeApi(initial: ResearchPlan[] = [], generate?: () => Promise<Response>) {
  const plans = [...initial];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url.endsWith("/tasks/t1/plans") && method === "GET")
      return json([...plans].reverse().map(summary));
    if (url.endsWith("/tasks/t1/plans/generate") && method === "POST") {
      if (generate) return generate();
      const plan = makePlan(plans.length + 1);
      plans.push(plan);
      return json(plan, 201);
    }
    const regen = url.match(/\/research-plans\/(p\d+)\/regenerate$/);
    if (regen && method === "POST") {
      const plan = makePlan(plans.length + 1);
      plans.push(plan);
      return json(plan, 201);
    }
    const get = url.match(/\/research-plans\/(p\d+)$/);
    if (get) return json(plans.find((p) => p.id === get[1]) ?? {}, 200);
    if (url.includes("/tasks/")) return json(TASK);
    return json({});
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, plans };
}

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const posts = (fetchMock: ReturnType<typeof vi.fn>) =>
  fetchMock.mock.calls.filter(([, init]) => (init as RequestInit | undefined)?.method === "POST");

afterEach(() => vi.unstubAllGlobals());

describe("PlanPanel — generation", () => {
  it("generates a plan from a draft task and shows it", async () => {
    const { fetchMock } = fakeApi();
    const user = userEvent.setup();
    render(<PlanPanel task={TASK} />, { wrapper });

    const button = await screen.findByRole("button", { name: /Generate Research Plan/ });
    expect(screen.getByText(/Planner/)).toBeInTheDocument();
    await user.click(button);

    expect(await screen.findByText("Plan title v1")).toBeInTheDocument();
    const [url] = posts(fetchMock)[0]!;
    expect(String(url)).toMatch(/\/tasks\/t1\/plans\/generate$/);
    // Phase 4 shows the lifecycle status; a new plan is not reviewed (and not approved).
    expect(screen.getByText("Not reviewed")).toBeInTheDocument();
    expect(screen.queryByText("Approved")).toBeNull();
  });

  it("shows a loading state and can't be submitted twice", async () => {
    let finish: (r: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => (finish = resolve));
    const { fetchMock } = fakeApi([], () => pending);
    const user = userEvent.setup();
    render(<PlanPanel task={TASK} />, { wrapper });

    await user.click(await screen.findByRole("button", { name: /Generate Research Plan/ }));
    const status = (await screen.findByText(/Generating the research plan/)).closest(
      '[role="status"]',
    ) as HTMLElement;
    expect(status).toHaveTextContent("Generating the research plan");
    expect(status).toHaveTextContent("No research runs");
    expect(status).not.toHaveTextContent(/%/); // no fake progress
    expect(screen.queryByRole("button", { name: /Generate Research Plan/ })).toBeNull();
    expect(posts(fetchMock)).toHaveLength(1);
    finish(new Response(JSON.stringify(makePlan(1)), { status: 201 }));
  });

  it("explains a failure and links to AI Providers when no planner is configured", async () => {
    fakeApi([], () =>
      json(
        {
          error: {
            code: "PLANNER_NOT_CONFIGURED",
            message: "No planner model is configured. In AI Providers, choose a primary model for the Planner role.",
            details: {},
            request_id: "r1",
          },
        },
        409,
      ),
    );
    const user = userEvent.setup();
    render(<PlanPanel task={TASK} />, { wrapper });
    await user.click(await screen.findByRole("button", { name: /Generate Research Plan/ }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("could not be generated");
    expect(alert).toHaveTextContent("No planner model is configured");
    expect(within(alert).getByRole("link", { name: "Open AI Providers" })).toHaveAttribute("href", "/ai-providers");
    // Can try again.
    expect(screen.getByRole("button", { name: /Generate Research Plan/ })).toBeEnabled();
  });

  it("explains a plan about a different topic and points to the planner model", async () => {
    fakeApi([], () =>
      json(
        {
          error: {
            code: "PLAN_TASK_MISMATCH",
            message: "The planner returned a plan about a different topic than this research task. Nothing was saved.",
            details: {},
            request_id: "r2",
          },
        },
        422,
      ),
    );
    const user = userEvent.setup();
    render(<PlanPanel task={TASK} />, { wrapper });
    await user.click(await screen.findByRole("button", { name: /Generate Research Plan/ }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("different topic");
    expect(within(alert).getByRole("link", { name: "Open AI Providers" })).toHaveAttribute("href", "/ai-providers");
  });

  it("generates the first plan by itself when New Research asks (?plan=1), once", async () => {
    const { fetchMock } = fakeApi();
    const started = vi.fn();
    render(
      <StrictMode>
        <PlanPanel task={TASK} autoGenerate onAutoGenerateStarted={started} />
      </StrictMode>,
      { wrapper },
    );
    expect(await screen.findByText("Plan title v1")).toBeInTheDocument();
    expect(posts(fetchMock)).toHaveLength(1);
    expect(started).toHaveBeenCalledTimes(1);
  });

  it("does not auto-generate when a plan already exists", async () => {
    const { fetchMock } = fakeApi([makePlan(1)]);
    render(<PlanPanel task={{ ...TASK, status: "awaiting_approval" }} autoGenerate />, { wrapper });
    expect(await screen.findByText("Version 1")).toBeInTheDocument();
    expect(posts(fetchMock)).toHaveLength(0);
  });

  it("does not offer generation for a task that can't be planned", async () => {
    fakeApi();
    render(<PlanPanel task={{ ...TASK, status: "approved" }} />, { wrapper });
    expect(await screen.findByRole("button", { name: /Generate Research Plan/ })).toBeDisabled();
  });
});

describe("PlanPanel — viewing a plan", () => {
  it("shows the overview and every section", async () => {
    fakeApi([makePlan(1)]);
    render(<PlanPanel task={{ ...TASK, status: "awaiting_approval" }} />, { wrapper });

    const user = userEvent.setup();
    expect(await screen.findByText("Version 1")).toBeInTheDocument();
    expect(screen.getAllByText("Plan title v1").length).toBeGreaterThan(0);
    expect(screen.getByText("plan-model")).toBeInTheDocument();
    expect(screen.getByText("Find Bengaluru AI startups and their funding.")).toBeInTheDocument();
    // The technical plan is collapsed until asked for.
    const toggle = screen.getByRole("button", { name: /View full technical plan/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Which AI startups are based in Bengaluru?")).toBeNull();
    await user.click(toggle);
    // Warnings from validation are visible, not hidden.
    expect(screen.getByText(/configurable defaults/)).toBeInTheDocument();
    // Scope
    expect(screen.getByText("Bengaluru, India")).toBeInTheDocument();
    expect(screen.getByText("Headquartered in Bengaluru")).toBeInTheDocument();
    // Questions
    expect(screen.getByText("Which AI startups are based in Bengaluru?")).toBeInTheDocument();
    // Fields table
    const fields = screen.getByRole("table", { name: "Data fields" });
    expect(within(fields).getByText("total_funding_usd")).toBeInTheDocument();
    expect(within(fields).getByText("Requested")).toBeInTheDocument();
    expect(within(fields).getByText("money")).toBeInTheDocument();
    // Subtasks
    expect(screen.getByText("Discover candidates")).toBeInTheDocument();
    expect(screen.getByText("high priority")).toBeInTheDocument();
    // Sources, verification, limits, estimates, risks
    const sources = screen.getByText("Source strategy").closest("details") as HTMLElement;
    expect(within(sources).getByText("Reputable news")).toBeInTheDocument();
    expect(screen.getByText(/No sources have been visited yet/)).toBeInTheDocument();
    expect(screen.getByText("Default (assumed)")).toBeInTheDocument();
    expect(screen.getByText(/not measured/)).toBeInTheDocument();
    expect(screen.getByText("28–160 pages")).toBeInTheDocument();
    expect(screen.getByText("Add founding year")).toBeInTheDocument();
    // The one primary action.
    expect(screen.getByRole("button", { name: /Approve & Run Now/ })).toBeEnabled();
  });

  it("lets you open earlier versions", async () => {
    const { fetchMock } = fakeApi([makePlan(1, "First plan"), makePlan(2, "Second plan")]);
    const user = userEvent.setup();
    render(<PlanPanel task={{ ...TASK, status: "awaiting_approval" }} />, { wrapper });

    expect(await screen.findByText("Second plan")).toBeInTheDocument();
    const picker = screen.getByLabelText("Plan version");
    expect(within(picker).getAllByRole("option")).toHaveLength(2);
    await user.selectOptions(picker, "p1");
    expect(await screen.findByText("First plan")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/research-plans/p1"))).toBe(true);
  });

  it("regenerates into a new version with feedback, keeping earlier ones", async () => {
    const { fetchMock } = fakeApi([makePlan(1)]);
    const user = userEvent.setup();
    render(<PlanPanel task={{ ...TASK, status: "awaiting_approval" }} />, { wrapper });

    await user.click(await screen.findByRole("button", { name: /Regenerate/ }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("creates version 2");
    expect(dialog).toHaveTextContent("Earlier versions are kept");
    await user.type(within(dialog).getByLabelText(/What should change/), "Add GitHub stars");
    await user.click(within(dialog).getByRole("button", { name: /Regenerate/ }));

    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
    const [url, init] = posts(fetchMock)[0]!;
    expect(String(url)).toMatch(/\/research-plans\/p1\/regenerate$/);
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ feedback: "Add GitHub stars" });
    expect(await screen.findByText("Plan title v2")).toBeInTheDocument();
    expect(within(screen.getByLabelText("Plan version")).getAllByRole("option")).toHaveLength(2);
  });
});

describe("formatRange", () => {
  it("formats estimate ranges", () => {
    expect(formatRange({ low: 28, high: 160, unit: "pages" })).toBe("28–160 pages");
    expect(formatRange({ low: 5, high: 5, unit: "minutes" })).toBe("5 minutes");
    expect(formatRange({ low: 0.12, high: 3.5, unit: "USD" })).toBe("$0.12–$3.50");
  });
});
