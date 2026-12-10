import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ReportExportMenu } from "@/features/runs/report-export";
import { errorJson, fakeRunsApi, FINISHED_RUN, makeWrapper } from "@/features/runs/test-fixtures";
import { dispositionFilename } from "@/lib/api-client";

const toastError = vi.fn();
vi.mock("sonner", () => ({ toast: { error: (m: string) => toastError(m), success: vi.fn() } }));

let saved: { href: string; download: string }[] = [];

beforeEach(() => {
  saved = [];
  toastError.mockReset();
  vi.stubGlobal("URL", Object.assign(URL, {
    createObjectURL: vi.fn(() => "blob:fake"),
    revokeObjectURL: vi.fn(),
  }));
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    saved.push({ href: this.href, download: this.download });
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Report export menu", () => {
  it("lists the five formats", async () => {
    fakeRunsApi({ run: FINISHED_RUN });
    const user = userEvent.setup();
    render(<ReportExportMenu runId="r1" />, { wrapper: makeWrapper() });
    await user.click(screen.getByRole("button", { name: /Export/ }));
    const items = await screen.findAllByRole("menuitem");
    expect(items.map((i) => i.textContent)).toEqual([
      "PDFTo read or print",
      "Word (.docx)To edit",
      "CSVVerified values, for spreadsheets",
      "MarkdownThe report as written",
      "JSONReport, sources and values",
    ]);
  });

  it("downloads with the server's filename", async () => {
    const { fetchMock } = fakeRunsApi({ run: FINISHED_RUN });
    const user = userEvent.setup();
    render(<ReportExportMenu runId="r1" />, { wrapper: makeWrapper() });
    await user.click(screen.getByRole("button", { name: /Export/ }));
    await user.click(await screen.findByRole("menuitem", { name: /Word/ }));
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]!.download).toBe("pare-report-café-2026-12-10.docx");
    expect(saved[0]!.href).toBe("blob:fake");
    const [input, init] = fetchMock.mock.calls.at(-1)!;
    expect(String(input)).toMatch(/\/runs\/r1\/report\/export\?format=docx$/);
    expect((init as RequestInit).credentials).toBe("include");
    expect(toastError).not.toHaveBeenCalled();
  });

  it("shows the API's error and saves nothing", async () => {
    fakeRunsApi({
      run: FINISHED_RUN,
      exportFile: () => errorJson(404, "REPORT_NOT_READY", "This run has no report yet."),
    });
    const user = userEvent.setup();
    render(<ReportExportMenu runId="r1" />, { wrapper: makeWrapper() });
    await user.click(screen.getByRole("button", { name: /Export/ }));
    await user.click(await screen.findByRole("menuitem", { name: /PDF/ }));
    await waitFor(() => expect(toastError).toHaveBeenCalledWith("Couldn't export the report: This run has no report yet."));
    expect(saved).toHaveLength(0);
  });
});

describe("dispositionFilename", () => {
  it("prefers the UTF-8 filename and falls back to the plain one", () => {
    expect(dispositionFilename(`attachment; filename="a.pdf"; filename*=UTF-8''caf%C3%A9.pdf`)).toBe("café.pdf");
    expect(dispositionFilename('attachment; filename="a b.pdf"')).toBe("a b.pdf");
    expect(dispositionFilename("attachment; filename=plain.csv")).toBe("plain.csv");
    expect(dispositionFilename(`attachment; filename="ok.md"; filename*=UTF-8''%E0%A4`)).toBe("ok.md");
    expect(dispositionFilename(null)).toBeNull();
  });
});
