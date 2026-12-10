import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Sidebar } from "@/components/layout/sidebar";
import { TASK } from "@/features/plans/test-fixtures";
import { makeWrapper } from "@/features/runs/test-fixtures";
import type { Project, ResearchTask } from "@/types/api";

let pathname = "/";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
const toastSuccess = vi.fn();
vi.mock("sonner", () => ({ toast: { success: (m: string) => toastSuccess(m), error: vi.fn() } }));

const json = (body: unknown, status = 200) =>
  Promise.resolve(new Response(JSON.stringify(body), { status }));
const page = <T,>(items: T[]) => ({ items, total: items.length, page: 1, page_size: 100, pages: 1 });

const project = (id: string, name: string, task_count: number): Project => ({
  id,
  name,
  description: null,
  task_count,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
});
const task = (id: string, title: string, project_id: string | null = null): ResearchTask => ({
  ...TASK,
  id,
  title,
  project_id,
  status: "completed",
});

const PROJECTS = [project("p1", "Startups", 2), project("p2", "Empty", 0)];
const TASKS = [
  task("t1", "Bengaluru AI startups", "p1"),
  task("t2", "Vector databases"),
  task("t3", "EV regulations", "p1"),
  task("t4", "Solar panels"),
];

function fakeApi() {
  let tasks = TASKS;
  let projects = PROJECTS;
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const path = url.pathname.replace(/^\/api\/v1/, "");
    if (path === "/projects") return json(page(projects));
    const project = /^\/projects\/(\w+)$/.exec(path);
    if (project && init?.method === "PATCH") {
      const { name } = JSON.parse(String(init.body)) as { name: string };
      projects = projects.map((p) => (p.id === project[1] ? { ...p, name } : p));
      return json(projects.find((p) => p.id === project[1]));
    }
    if (project && init?.method === "DELETE") {
      projects = projects.filter((p) => p.id !== project[1]);
      tasks = tasks.map((t) => (t.project_id === project[1] ? { ...t, project_id: null } : t));
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    const title = /^\/tasks\/(\w+)\/title$/.exec(path);
    if (title && init?.method === "PUT") {
      const body = JSON.parse(String(init.body)) as { title: string };
      tasks = tasks.map((t) => (t.id === title[1] ? { ...t, title: body.title } : t));
      return json(tasks.find((t) => t.id === title[1]));
    }
    const one = /^\/tasks\/(\w+)$/.exec(path);
    if (one && init?.method === "DELETE") {
      tasks = tasks.filter((t) => t.id !== one[1]);
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (path === "/tasks") return json(page(tasks));
    const move = /^\/tasks\/(\w+)\/project$/.exec(path);
    if (move && init?.method === "PUT") {
      const { project_id } = JSON.parse(String(init.body)) as { project_id: string | null };
      tasks = tasks.map((t) => (t.id === move[1] ? { ...t, project_id } : t));
      return json(tasks.find((t) => t.id === move[1]));
    }
    return json({ error: { code: "NOT_FOUND", message: "no fake" } }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

beforeEach(() => {
  pathname = "/";
  localStorage.clear();
  toastSuccess.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

const renderSidebar = () => render(<Sidebar />, { wrapper: makeWrapper() });

describe("Sidebar", () => {
  it("puts New Research first, then projects, then recent research outside projects", async () => {
    fakeApi();
    renderSidebar();
    expect(screen.getByRole("link", { name: "New Research" })).toHaveAttribute("href", "/research/new");
    const recent = await screen.findByText("Vector databases");
    const recentList = recent.closest("ul")!;
    expect(recentList).toHaveAttribute("id", "sidebar-recent");
    expect(within(recentList).getAllByRole("link").map((a) => a.textContent)).toEqual([
      "Vector databases(Completed)",
      "Solar panels(Completed)",
    ]);
    // Project groups start collapsed unless they hold the page you're on.
    const startups = screen.getByRole("button", { name: "Startups" });
    expect(startups).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Bengaluru AI startups")).toBeNull();
    await userEvent.click(startups);
    const group = document.getElementById("sidebar-project-p1")!;
    expect(within(group).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual([
      "/research/t1",
      "/research/t3",
    ]);
    await userEvent.click(screen.getByRole("button", { name: "Empty" }));
    expect(screen.getByText("No research yet")).toBeInTheDocument();
  });

  it("opens the project of the page you're on and marks it", async () => {
    fakeApi();
    pathname = "/research/t3/runs/r1";
    renderSidebar();
    const link = await screen.findByRole("link", { name: /EV regulations/ });
    expect(link).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Startups" })).toHaveAttribute("aria-expanded", "true");
  });

  it("remembers collapsed groups", async () => {
    fakeApi();
    const { unmount } = renderSidebar();
    await screen.findByText("Vector databases");
    await userEvent.click(screen.getByRole("button", { name: "Recent Research" }));
    expect(screen.queryByText("Vector databases")).toBeNull();
    expect(JSON.parse(localStorage.getItem("pare.sidebar.open")!)).toMatchObject({ recent: false });
    unmount();
    renderSidebar();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Recent Research" })).toHaveAttribute("aria-expanded", "false"),
    );
  });

  it("moves a task into a project from its menu", async () => {
    const fetchMock = fakeApi();
    const user = userEvent.setup();
    renderSidebar();
    await screen.findByText("Vector databases");
    await user.click(screen.getByRole("button", { name: "Options for Vector databases" }));
    await user.click(await screen.findByRole("menuitem", { name: "Move to project…" }));
    const dialog = await screen.findByRole("dialog", { name: "Move to project" });
    await user.selectOptions(within(dialog).getByLabelText("Project"), "p1");
    await user.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith("Moved to Startups"));
    const put = fetchMock.mock.calls.find(([, init]) => (init as RequestInit | undefined)?.method === "PUT")!;
    expect(String(put[0])).toMatch(/\/tasks\/t2\/project$/);
    expect(JSON.parse(String((put[1] as RequestInit).body))).toEqual({ project_id: "p1" });
    // The list refreshes: it leaves Recent Research.
    await waitFor(() =>
      expect(within(document.getElementById("sidebar-recent")!).queryByText("Vector databases")).toBeNull(),
    );
  });

  it("renames a task from its menu", async () => {
    const fetchMock = fakeApi();
    const user = userEvent.setup();
    renderSidebar();
    await screen.findByText("Vector databases");
    await user.click(screen.getByRole("button", { name: "Options for Vector databases" }));
    await user.click(await screen.findByRole("menuitem", { name: "Rename…" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename research" });
    const input = within(dialog).getByLabelText("Title");
    await user.clear(input);
    await user.type(input, "Vector DB pricing{Enter}");
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith("Research renamed"));
    const put = fetchMock.mock.calls.find(([url]) => String(url).endsWith("/tasks/t2/title"))!;
    expect(JSON.parse(String((put[1] as RequestInit).body))).toEqual({ title: "Vector DB pricing" });
    expect(await screen.findByText("Vector DB pricing")).toBeInTheDocument();
  });

  it("deletes a task after confirmation", async () => {
    const fetchMock = fakeApi();
    const user = userEvent.setup();
    renderSidebar();
    await screen.findByText("Solar panels");
    await user.click(screen.getByRole("button", { name: "Options for Solar panels" }));
    await user.click(await screen.findByRole("menuitem", { name: "Delete…" }));
    const confirm = await screen.findByRole("alertdialog");
    expect(fetchMock.mock.calls.some(([, i]) => (i as RequestInit | undefined)?.method === "DELETE")).toBe(false);
    await user.click(within(confirm).getByRole("button", { name: "Delete task" }));
    await waitFor(() => expect(screen.queryByText("Solar panels")).toBeNull());
  });

  it("renames a project and deletes it, keeping its research", async () => {
    const fetchMock = fakeApi();
    const user = userEvent.setup();
    renderSidebar();
    await screen.findByRole("button", { name: "Startups" });
    await user.click(screen.getByRole("button", { name: "Options for project Startups" }));
    await user.click(await screen.findByRole("menuitem", { name: "Rename…" }));
    const dialog = await screen.findByRole("dialog", { name: "Rename project" });
    await user.clear(within(dialog).getByLabelText("Name"));
    await user.type(within(dialog).getByLabelText("Name"), "AI startups{Enter}");
    expect(await screen.findByRole("button", { name: "AI startups" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Options for project AI startups" }));
    await user.click(await screen.findByRole("menuitem", { name: "Delete…" }));
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm).toHaveTextContent("They will move to Recent Research. They are not deleted.");
    await user.click(within(confirm).getByRole("button", { name: "Delete project" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "AI startups" })).toBeNull());
    const del = fetchMock.mock.calls.find(
      ([, i]) => (i as RequestInit | undefined)?.method === "DELETE",
    )!;
    expect(String(del[0])).toMatch(/\/projects\/p1\?detach_tasks=true$/);
    const recent = document.getElementById("sidebar-recent")!;
    expect(await within(recent).findByText("Bengaluru AI startups")).toBeInTheDocument();
    expect(within(recent).getByText("EV regulations")).toBeInTheDocument();
  });

  it("keeps the app's pages at the bottom", async () => {
    fakeApi();
    renderSidebar();
    const main = screen.getByRole("navigation", { name: "Main" });
    expect(within(main).getByRole("link", { name: "AI Providers" })).toHaveAttribute("href", "/ai-providers");
    expect(within(main).getByRole("link", { name: "Settings" })).toBeInTheDocument();
  });
});
