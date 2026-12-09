import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { parseBlocks, parseInline, ReportMarkdown, safeHref, splitRow } from "./report-markdown";

const CITABLE = new Set(["S1", "S2"]);

function show(content: string, onCite = vi.fn()) {
  const { container } = render(
    <ReportMarkdown content={content} citable={CITABLE} onCite={onCite} />,
  );
  return { container, onCite };
}

describe("ReportMarkdown blocks", () => {
  it("renders headings one level below the page title, lists and emphasis", () => {
    const { container } = show(
      "# Report\n\n## Acme\n\nAcme is **big** and *new*, see `code`.\n\n- one\n- two\n  continued\n\n1. first\n2. second",
    );
    expect(screen.getByRole("heading", { level: 2, name: "Report" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 3, name: "Acme" })).toBeInTheDocument();
    expect(container.querySelector("strong")).toHaveTextContent("big");
    expect(container.querySelector("em")).toHaveTextContent("new");
    expect(container.querySelector("code")).toHaveTextContent("code");
    const [ul, ol] = screen.getAllByRole("list") as [HTMLElement, HTMLElement];
    expect(within(ul).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "one",
      "two continued",
    ]);
    expect(ol.tagName).toBe("OL");
  });

  it("renders a table with alignment, inline formatting and citations in cells", async () => {
    const { container, onCite } = show(
      [
        "| Company | Funding | Year |",
        "|:--------|--------:|:----:|",
        "| **Acme** | 10 million [S1] | 2019 |",
        "| Beta \\| Co | 5 million [S2] |",
        "| Gamma | 1 | 2020 | extra |",
      ].join("\n"),
    );
    const table = screen.getByRole("table");
    expect(within(table).getAllByRole("columnheader").map((th) => th.textContent)).toEqual([
      "Company",
      "Funding",
      "Year",
    ]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell").map((c) => c.textContent))).toEqual([
      ["Acme", "10 million [S1]", "2019"],
      ["Beta | Co", "5 million [S2]", ""], // padded
      ["Gamma", "1", "2020"], // extra cell dropped
    ]);
    expect(container.querySelector("td strong")).toHaveTextContent("Acme");
    const cells = within(rows[0]!).getAllByRole("cell");
    expect(cells[1]).toHaveClass("text-right");
    expect(cells[2]).toHaveClass("text-center");
    await userEvent.click(within(rows[1]!).getByRole("button", { name: "Show source S2" }));
    expect(onCite).toHaveBeenCalledWith("S2");
  });

  it("keeps pipe text without a separator row as a paragraph", () => {
    const { container } = show("| not | a table |\n| still | text |");
    expect(container.querySelector("table")).toBeNull();
    expect(container.querySelector("p")).toHaveTextContent("| not | a table | | still | text |");
  });

  it("renders blockquotes, including lists and citations inside", () => {
    const { container } = show("> Acme raised **10 million** [S1].\n> - quoted item\n\nAfter.");
    const quote = container.querySelector("blockquote")!;
    expect(quote).toBeInTheDocument();
    expect(within(quote).getByRole("button", { name: "Show source S1" })).toBeInTheDocument();
    expect(within(quote).getByRole("listitem")).toHaveTextContent("quoted item");
    expect(container.querySelectorAll("p")[1]).toHaveTextContent("After.");
  });

  it("renders fenced code and rules as text", () => {
    const { container } = show("```\n<b>raw</b> [S1]\n```\n\n---");
    expect(container.querySelector("pre")).toHaveTextContent("<b>raw</b> [S1]");
    expect(container.querySelector("pre b")).toBeNull();
    expect(container.querySelector("hr")).toBeInTheDocument();
  });
});

describe("ReportMarkdown citations and links", () => {
  it("turns known [Sn] into buttons and leaves unknown ids as text", async () => {
    const { onCite } = show("Funding 10 million [S1], also [S9] and [s1] and [S01].");
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(1);
    await userEvent.click(buttons[0]!);
    expect(onCite).toHaveBeenCalledWith("S1");
    expect(screen.getByText(/\[S9\] and \[s1\] and \[S01\]/)).toBeInTheDocument();
  });

  it("links http(s) URLs safely and trims sentence punctuation", () => {
    show("See [the page](https://acme.example/about) and https://acme.example/news.");
    const links = screen.getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "https://acme.example/about",
      "https://acme.example/news",
    ]);
    for (const a of links) {
      expect(a).toHaveAttribute("rel", "noopener noreferrer nofollow");
      expect(a).toHaveAttribute("target", "_blank");
    }
  });

  it("never creates HTML or unsafe links from report text", () => {
    const { container } = show(
      [
        "<script>alert(1)</script>",
        '<img src=x onerror="alert(1)">',
        "[click](javascript:alert(1)) [data](data:text/html,hi) [rel](/relative)",
        "&lt;b&gt;entity&lt;/b&gt; <a href=\"https://evil.example\">x</a>",
        "| <b>cell</b> | [y](javascript:alert(2)) |\n|---|---|\n| <i>v</i> | ok |",
      ].join("\n\n"),
    );
    for (const tag of ["script", "img", "b", "i", "iframe"]) {
      expect(container.querySelector(tag)).toBeNull();
    }
    // The only link is the bare https URL inside the raw <a> text, autolinked as a plain safe
    // link; nothing came from the javascript:, data: or relative links.
    const hrefs = [...container.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual(["https://evil.example/"]);
    // Unsafe links stay inert text: the javascript: one verbatim, the others as their labels.
    expect(container).toHaveTextContent("[click](javascript:alert(1)) data rel");
    expect(container).toHaveTextContent("<script>alert(1)</script>");
    expect(container).toHaveTextContent("&lt;b&gt;entity&lt;/b&gt;");
    expect(container.querySelector("th")).toHaveTextContent("<b>cell</b>");
    expect(container.querySelector("td")).toHaveTextContent("<i>v</i>");
  });
});

describe("parsers", () => {
  it("safeHref accepts only absolute http(s) URLs", () => {
    expect(safeHref("https://a.example/x")).toBe("https://a.example/x");
    expect(safeHref("http://a.example")).toBe("http://a.example/");
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("JAVASCRIPT:alert(1)")).toBeNull();
    expect(safeHref("data:text/html,x")).toBeNull();
    expect(safeHref("//evil.example")).toBeNull();
    expect(safeHref("/relative")).toBeNull();
  });

  it("splitRow handles outer pipes and escaped pipes", () => {
    expect(splitRow("| a | b \\| c | d |")).toEqual(["a", "b | c", "d"]);
    expect(splitRow("a | b")).toEqual(["a", "b"]);
  });

  it("parseInline picks the earliest token", () => {
    expect(parseInline("x [S1] **y**").map((n) => n.kind)).toEqual([
      "text",
      "cite",
      "text",
      "strong",
    ]);
  });

  it("parseBlocks separates a paragraph from a following table", () => {
    const blocks = parseBlocks("Intro line\n| a | b |\n|---|---|\n| 1 | 2 |");
    expect(blocks.map((b) => b.kind)).toEqual(["paragraph", "table"]);
  });
});
