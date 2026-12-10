import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import {
  BrowserStatusView,
  configRows,
  formatBytes,
  formatSeconds,
} from "@/features/browser/browser-status";
import { makeWrapper } from "@/features/runs/test-fixtures";
import type { BrowserStatus } from "@/types/api";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const ZERO = { captured: 0, blocked: 0, robots_disallowed: 0, unsafe_url: 0, skipped: 0, failed: 0 };

function makeStatus(overrides: Partial<BrowserStatus> = {}): BrowserStatus {
  return {
    generated_at: "2026-12-10T10:00:00Z",
    worker: {
      status: "online",
      last_seen_at: "2026-12-10T09:59:50Z",
      jobs_ongoing: 1,
      queued_jobs: 0,
      detail: "A worker is running.",
    },
    runs: { queued: 0, running: 1 },
    config: {
      fetch_timeout_seconds: 20,
      fetch_max_bytes: 5_000_000,
      fetch_max_text_chars: 200_000,
      fetch_domain_interval_seconds: 2,
      fetch_allowed_ports: [80, 443],
      fetch_user_agent: "PAREBot/0.1 (personal research engine)",
      robots_cache_seconds: 3600,
      search_results_per_query: 10,
      run_max_sources: 30,
      worker_max_jobs: 4,
      worker_job_timeout_seconds: 3600,
      run_lease_seconds: 120,
      run_max_attempts: 3,
      run_cancel_check_seconds: 2,
    },
    cooldowns: [{ domain: "acme.co.uk", next_allowed_at: "2026-12-10T10:00:05Z", seconds_remaining: 5 }],
    recent: {
      window_hours: 24,
      since: "2026-12-09T10:00:00Z",
      totals: { ...ZERO, captured: 2, blocked: 1, failed: 1 },
      truncated: false,
      domains: [
        { domain: "acme.co.uk", total: 3, ...ZERO, captured: 2, failed: 1, last_fetched_at: "2026-12-10T09:59:00Z" },
        { domain: "example.org", total: 1, ...ZERO, blocked: 1, last_fetched_at: "2026-12-10T09:58:00Z" },
      ],
    },
    ...overrides,
  };
}

function stubStatus(byWindow: (hours: number) => BrowserStatus | Response) {
  const fetchMock = vi.fn((input: RequestInfo | URL) => {
    const url = new URL(String(input));
    const result = byWindow(Number(url.searchParams.get("window_hours")));
    return Promise.resolve(
      result instanceof Response ? result : new Response(JSON.stringify(result), { status: 200 }),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderPage() {
  return render(<BrowserStatusView />, { wrapper: makeWrapper() });
}

describe("Browser Manager", () => {
  it("shows the worker, settings in plain words, cooldowns and recent sources", async () => {
    stubStatus(() => makeStatus());
    renderPage();
    expect(await screen.findByText("Online")).toBeInTheDocument();
    expect(screen.getByText("A worker is running.")).toBeInTheDocument();

    const settings = screen.getByRole("list", { name: "Site cooldowns" });
    expect(within(settings).getByText("acme.co.uk")).toBeInTheDocument();

    const config = screen.getByLabelText("Fetch settings");
    expect(within(config).getByText("Wait between requests to one site").nextSibling).toHaveTextContent("2 s");
    expect(within(config).getByText("Page size limit").nextSibling).toHaveTextContent("5 MB");
    expect(screen.getByText("PAREBot/0.1 (personal research engine)")).toBeInTheDocument();

    const table = screen.getByRole("table", { name: "Sources by site" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3); // header + 2 sites
    expect(within(rows[1]!).getByText("acme.co.uk")).toBeInTheDocument();
    // Blocked counts stand out, with the "never bypassed" note.
    const blocked = within(rows[2]!).getAllByRole("cell")[3]!;
    expect(blocked).toHaveTextContent("1");
    expect(blocked).toHaveClass("text-warning");
    expect(screen.getByText(/never bypassed/)).toBeInTheDocument();
    expect(screen.getByText("Blocked: 1")).toBeInTheDocument();
  });

  it("counts a cooldown down each second", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    vi.setSystemTime(new Date("2026-12-10T10:00:00Z"));
    stubStatus(() => makeStatus());
    renderPage();
    expect(await screen.findByText("next request in 5 s")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(3000));
    expect(screen.getByText("next request in 2 s")).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(3000));
    expect(screen.getByText("ready")).toBeInTheDocument();
  });

  it("switches the window to the last 7 days", async () => {
    const fetchMock = stubStatus((hours) =>
      hours === 168
        ? makeStatus({
            recent: { ...makeStatus().recent, window_hours: 168, totals: { ...ZERO, captured: 9 } },
          })
        : makeStatus(),
    );
    renderPage();
    await screen.findByText("Captured: 2");
    await userEvent.click(screen.getByRole("radio", { name: "Last 7 days" }));
    expect(await screen.findByText("Captured: 9")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("window_hours=168"))).toBe(true);
    expect(screen.getByRole("radio", { name: "Last 7 days" })).toHaveAttribute("aria-checked", "true");
  });

  it("has clear empty states", async () => {
    stubStatus(() =>
      makeStatus({
        cooldowns: [],
        recent: { ...makeStatus().recent, totals: ZERO, domains: [] },
      }),
    );
    renderPage();
    expect(await screen.findByText("No site is cooling down right now.")).toBeInTheDocument();
    expect(screen.getByText(/haven.t read any pages in this period/)).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByText(/never bypassed/)).toBeNull();
  });

  it.each([
    ["offline", "Offline"],
    ["unknown", "Unknown"],
  ] as const)("explains a %s worker when runs are waiting", async (status, label) => {
    stubStatus(() =>
      makeStatus({
        worker: { status, last_seen_at: null, jobs_ongoing: null, queued_jobs: null, detail: "Nothing heard." },
        runs: { queued: 2, running: 0 },
      }),
    );
    renderPage();
    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(screen.getByText("Your queued runs start when a worker is running.")).toBeInTheDocument();
  });

  it("shows an error with a retry", async () => {
    stubStatus(
      () =>
        new Response(
          JSON.stringify({ error: { code: "INTERNAL_ERROR", message: "Something broke.", details: {}, request_id: null } }),
          { status: 500 },
        ),
    );
    renderPage();
    expect(await screen.findByText("Couldn't load the browser status")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: /Try again|Retry/ })).toBeInTheDocument());
  });
});

describe("formatting", () => {
  it("formats sizes and durations", () => {
    expect(formatBytes(5_000_000)).toBe("5 MB");
    expect(formatBytes(1_500)).toBe("1.5 kB");
    expect(formatBytes(500)).toBe("500 bytes");
    expect(formatSeconds(3600)).toBe("1 h");
    expect(formatSeconds(120)).toBe("2 min");
    expect(formatSeconds(2.5)).toBe("2.5 s");
    expect(configRows(makeStatus().config)).toContainEqual(["Allowed ports", "80, 443"]);
  });
});
