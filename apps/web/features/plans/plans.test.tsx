import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PlanPanel } from "@/features/plans/plan-panel";
import { formatRange } from "@/features/plans/plan-view";
import type { ResearchPlan, ResearchPlanSummary, ResearchTask } from "@/types/api";

const TASK: ResearchTask = {
  id: "t1",
  title: "Bengaluru AI startups",
  objective: "Identify AI startups in Bengaluru with public funding.",
  description: null,
  status: "draft",
  project_id: null,
  project: null,
  hints: {
    target_count: null,
    required_fields: [],
    verification_requirements: null,
    scope_constraints: null,
    max_target_entities: null,
    max_execution_minutes: null,
    max_ai_cost_usd: null,
  },
  status_changed_at: "2026-11-29T10:00:00Z",
  created_at: "2026-11-29T10:00:00Z",
  updated_at: "2026-11-29T10:00:00Z",
  is_editable: true,
  is_deletable: true,
};

function makePlan(version: number, title = `Plan title v${version}`): ResearchPlan {
  return {
    id: `p${version}`,
    task_id: "t1",
    version,
    status: "generated",
    source: version === 1 ? "generated" : "regenerated",
    title,
    content_hash: "a".repeat(64),
    planner_provider: "Planner AI",
    planner_model: "plan-model",
    routing_role: "planner",
    created_at: `2026-11-29T1${version}:00:00Z`,
    parent_plan_id: version === 1 ? null : `p${version - 1}`,
    schema_version: 1,
    prompt_version: "planner-v1",
    feedback: null,
    objective_summary: "Find Bengaluru AI startups and their funding.",
    validation: { warnings: ["No value was given for max_depth; PARE used its configurable defaults."], repairs: 0 },
    generation: {
      attempts: 1,
      latency_ms: 4000,
      input_tokens: 1200,
      output_tokens: 900,
      est_cost_usd: null,
      used_fallback: false,
    },
    input_snapshot: {},
    is_latest: true,
    content: {
      schema_version: 1,
      title,
      objective_summary: "Find Bengaluru AI startups and their funding.",
      scope: {
        research_topic: "AI startups in Bengaluru",
        geographic_scope: "Bengaluru, India",
        time_period: null,
        target_entity_count: 25,
        target_entity_type: "Company",
        inclusion_criteria: ["Headquartered in Bengaluru"],
        exclusion_criteria: ["Subsidiaries"],
        assumptions: ["AI is central to the product"],
        limitations: ["Private funding may be undisclosed"],
      },
      research_questions: [
        {
          question_id: "q1",
          research_question: "Which AI startups are based in Bengaluru?",
          purpose: "Build the candidate list",
          related_fields: ["company_name"],
        },
      ],
      data_fields: [
        {
          field_name: "company_name",
          field_description: "Company name",
          data_type: "string",
          required: true,
          verification_required: false,
          expected_source_types: ["official_website"],
          extraction_instructions: "Use the official name",
          user_requested: true,
        },
        {
          field_name: "total_funding_usd",
          field_description: "Reported funding",
          data_type: "money",
          required: false,
          verification_required: true,
          expected_source_types: ["news"],
          extraction_instructions: "Sum of rounds",
          user_requested: false,
        },
      ],
      suggested_fields: [],
      subtasks: [
        {
          subtask_id: "s1",
          title: "Discover candidates",
          description: "Find candidates in directories and news.",
          objective: "Candidate list",
          search_queries: ["Bengaluru AI startups"],
          target_entities: [],
          required_fields: ["company_name"],
          expected_output: "List of companies",
          source_requirements: [],
          dependencies: [],
          priority: "high",
        },
      ],
      source_strategy: {
        categories: [
          {
            category: "news",
            why_relevant: "Funding announcements.",
            information_provided: "Funding rounds",
            expected_reliability: "medium",
            independent_verification_required: true,
          },
        ],
        notes: [],
      },
      verification_strategy: {
        fields_requiring_verification: ["total_funding_usd"],
        min_independent_sources: 2,
        source_independence_rules: ["Different publishers"],
        conflict_detection: [],
        missing_data_handling: [],
        evidence_requirements: [],
        confidence_criteria: [],
      },
      limits: {
        max_target_entities: 30,
        max_subtasks: 4,
        max_search_queries: 10,
        max_pages_per_entity: 6,
        max_depth: 2,
        max_execution_minutes: 90,
        max_ai_cost_usd: 3,
        stop_conditions: ["Stop when any limit above is reached."],
      },
      limit_sources: [
        { limit: "max_target_entities", value: 30, source: "planner", note: null },
        { limit: "max_depth", value: 2, source: "default", note: "Assumed: configurable default." },
      ],
      estimates: {
        kind: "estimate",
        subtask_count: 1,
        search_query_count: 1,
        target_entities: 25,
        potential_sources: { low: 3, high: 10, unit: "sources" },
        pages_to_fetch: { low: 28, high: 160, unit: "pages" },
        extracted_values: { low: 30, high: 50, unit: "values" },
        duration_minutes: { low: 1, high: 6, unit: "minutes" },
        ai_cost_usd: null,
        ai_cost_basis: "Not estimated: no prices are set for the model that will extract data.",
        basis: ["3–10 useful results per search query."],
      },
      risks: {
        research_difficulties: ["Funding is often undisclosed"],
        data_availability_risks: [],
        source_reliability_risks: [],
        ambiguous_requirements: [],
        duplication_risks: [],
        scope_limitations: [],
        recommendations: ["Add founding year"],
      },
    },
  };
}

function summary(p: ResearchPlan): ResearchPlanSummary {
  const { id, task_id, version, status, source, title, content_hash, planner_provider, planner_model, routing_role, created_at } = p;
  return { id, task_id, version, status, source, title, content_hash, planner_provider, planner_model, routing_role, created_at };
}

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
    expect(screen.getByText("Not approved")).toBeInTheDocument();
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

    expect(await screen.findByText("Version 1")).toBeInTheDocument();
    expect(screen.getAllByText("Plan title v1").length).toBeGreaterThan(0);
    expect(screen.getByText("plan-model")).toBeInTheDocument();
    expect(screen.getByText("Find Bengaluru AI startups and their funding.")).toBeInTheDocument();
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
    expect(screen.getByText("Reputable news")).toBeInTheDocument();
    expect(screen.getByText(/No sources have been visited yet/)).toBeInTheDocument();
    expect(screen.getByText("Default (assumed)")).toBeInTheDocument();
    expect(screen.getByText(/not measured/)).toBeInTheDocument();
    expect(screen.getByText("28–160 pages")).toBeInTheDocument();
    expect(screen.getByText("Add founding year")).toBeInTheDocument();
    // No approval in this phase.
    expect(screen.queryByRole("button", { name: /approve/i })).toBeNull();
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
