"use client";

import { Fragment, type ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * A small Markdown renderer for PARE reports.
 *
 * Reports are model-written text that passed the Citation Guard, but they are still untrusted:
 * everything here becomes React elements and text nodes (never `dangerouslySetInnerHTML`), so
 * raw HTML in a report shows up as literal text. Links render only for http(s) URLs. Supported:
 * headings, paragraphs, bullet and numbered lists, blockquotes, tables, fenced code, rules,
 * **bold**, *italic*, `code`, [links](https://…), bare URLs and [Sn] citations.
 */

// --- blocks -------------------------------------------------------------------------------------

export type Align = "left" | "center" | "right" | null;

export type Block =
  | { kind: "heading"; level: number; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "quote"; blocks: Block[] }
  | { kind: "table"; header: string[]; align: Align[]; rows: string[][] }
  | { kind: "code"; text: string }
  | { kind: "rule" };

const HEADING = /^(#{1,6})\s+(.*?)\s*#*\s*$/;
const BULLET = /^\s*[-*+]\s+(.*)$/;
const NUMBERED = /^\s*\d{1,9}[.)]\s+(.*)$/;
const RULE = /^\s*([-*_])(\s*\1){2,}\s*$/;
const FENCE = /^\s*```/;
const QUOTE = /^\s*>\s?(.*)$/;
const TABLE_ROW = /^\s*\|.*\|\s*$/;
const TABLE_SEPARATOR = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;
const MAX_QUOTE_DEPTH = 3;

/** Split a table row on unescaped pipes; `\|` stays a literal pipe. */
export function splitRow(line: string): string[] {
  let row = line.trim();
  if (row.startsWith("|")) row = row.slice(1);
  if (row.endsWith("|") && !row.endsWith("\\|")) row = row.slice(0, -1);
  const cells: string[] = [];
  let current = "";
  for (let i = 0; i < row.length; i++) {
    const ch = row[i];
    if (ch === "\\" && row[i + 1] === "|") {
      current += "|";
      i++;
    } else if (ch === "|") {
      cells.push(current.trim());
      current = "";
    } else {
      current += ch;
    }
  }
  cells.push(current.trim());
  return cells;
}

function alignOf(cell: string): Align {
  const c = cell.trim();
  const left = c.startsWith(":");
  const right = c.endsWith(":");
  if (left && right) return "center";
  if (right) return "right";
  if (left) return "left";
  return null;
}

function fit(cells: string[], width: number): string[] {
  return cells.length >= width
    ? cells.slice(0, width)
    : [...cells, ...Array<string>(width - cells.length).fill("")];
}

function startsBlock(line: string, next: string | undefined): boolean {
  return (
    HEADING.test(line) ||
    BULLET.test(line) ||
    NUMBERED.test(line) ||
    RULE.test(line) ||
    FENCE.test(line) ||
    QUOTE.test(line) ||
    (TABLE_ROW.test(line) && next !== undefined && TABLE_SEPARATOR.test(next))
  );
}

export function parseBlocks(markdown: string, depth = 0): Block[] {
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  const n = lines.length;
  const at = (k: number): string => lines[k] ?? "";
  const blocks: Block[] = [];
  let i = 0;
  while (i < n) {
    const line = at(i);
    if (!line.trim()) {
      i++;
      continue;
    }
    if (FENCE.test(line)) {
      const body: string[] = [];
      i++;
      while (i < n && !FENCE.test(at(i))) body.push(at(i++));
      i++; // closing fence (or end of text)
      blocks.push({ kind: "code", text: body.join("\n") });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({ kind: "heading", level: (heading[1] ?? "#").length, text: heading[2] ?? "" });
      i++;
      continue;
    }
    if (RULE.test(line)) {
      blocks.push({ kind: "rule" });
      i++;
      continue;
    }
    if (QUOTE.test(line)) {
      const inner: string[] = [];
      while (i < n && QUOTE.test(at(i))) inner.push(QUOTE.exec(at(i++))?.[1] ?? "");
      blocks.push(
        depth < MAX_QUOTE_DEPTH
          ? { kind: "quote", blocks: parseBlocks(inner.join("\n"), depth + 1) }
          : { kind: "quote", blocks: [{ kind: "paragraph", text: inner.join(" ") }] },
      );
      continue;
    }
    if (TABLE_ROW.test(line) && i + 1 < n && TABLE_SEPARATOR.test(at(i + 1))) {
      const header = splitRow(line);
      const align = fit(splitRow(at(i + 1)), header.length).map(alignOf);
      i += 2;
      const rows: string[][] = [];
      while (i < n && TABLE_ROW.test(at(i))) {
        rows.push(fit(splitRow(at(i++)), header.length));
      }
      blocks.push({ kind: "table", header, align, rows });
      continue;
    }
    const bullet = BULLET.test(line);
    if (bullet || NUMBERED.test(line)) {
      const pattern = bullet ? BULLET : NUMBERED;
      const items: string[] = [];
      while (i < n && at(i).trim()) {
        const current = at(i);
        const item = pattern.exec(current);
        if (item) items.push(item[1] ?? "");
        else if (
          /^\s+\S/.test(current) &&
          items.length &&
          !startsBlock(current, i + 1 < n ? at(i + 1) : undefined)
        )
          items[items.length - 1] += ` ${current.trim()}`; // continuation line
        else break;
        i++;
      }
      blocks.push({ kind: "list", ordered: !bullet, items });
      continue;
    }
    const text: string[] = [line.trim()];
    i++;
    while (i < n && at(i).trim() && !startsBlock(at(i), i + 1 < n ? at(i + 1) : undefined)) {
      text.push(at(i++).trim());
    }
    blocks.push({ kind: "paragraph", text: text.join(" ") });
  }
  return blocks;
}

// --- inline -------------------------------------------------------------------------------------

export type Inline =
  | { kind: "text"; text: string }
  | { kind: "code"; text: string }
  | { kind: "strong"; children: Inline[] }
  | { kind: "em"; children: Inline[] }
  | { kind: "link"; href: string | null; children: Inline[] }
  | { kind: "cite"; id: string };

const INLINE_PATTERNS: [Inline["kind"] | "url", RegExp][] = [
  ["code", /`([^`\n]+)`/],
  ["cite", /\[S([1-9][0-9]*)\]/],
  ["link", /\[([^\]\n]+)\]\(([^()\s]+)\)/],
  ["strong", /\*\*(?=\S)([^*\n]+?)\*\*/],
  ["em", /\*(?=\S)([^*\n]+?)\*/],
  ["url", /https?:\/\/[^\s<>()[\]"'`]+/i],
];

/** Only absolute http(s) URLs become links; anything else (javascript:, data:, relative) is text. */
export function safeHref(raw: string): string | null {
  try {
    const url = new URL(raw);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : null;
  } catch {
    return null;
  }
}

export function parseInline(text: string, depth = 0): Inline[] {
  const out: Inline[] = [];
  let rest = text;
  while (rest) {
    let best: { kind: Inline["kind"] | "url"; match: RegExpExecArray } | null = null;
    for (const [kind, pattern] of INLINE_PATTERNS) {
      const match = pattern.exec(rest);
      if (match && (!best || match.index < best.match.index)) best = { kind, match };
    }
    if (!best) {
      out.push({ kind: "text", text: rest });
      break;
    }
    const { kind, match } = best;
    let whole = match[0];
    if (match.index > 0) out.push({ kind: "text", text: rest.slice(0, match.index) });
    const nested = (s: string): Inline[] =>
      depth < 4 ? parseInline(s, depth + 1) : [{ kind: "text", text: s }];
    const g1 = match[1] ?? "";
    switch (kind) {
      case "code":
        out.push({ kind: "code", text: g1 });
        break;
      case "cite":
        out.push({ kind: "cite", id: `S${g1}` });
        break;
      case "link":
        out.push({ kind: "link", href: safeHref(match[2] ?? ""), children: nested(g1) });
        break;
      case "strong":
        out.push({ kind: "strong", children: nested(g1) });
        break;
      case "em":
        out.push({ kind: "em", children: nested(g1) });
        break;
      case "url": {
        whole = whole.replace(/[.,;:!?]+$/, ""); // sentence punctuation isn't part of the URL
        out.push({ kind: "link", href: safeHref(whole), children: [{ kind: "text", text: whole }] });
        break;
      }
      default:
        out.push({ kind: "text", text: whole });
    }
    rest = rest.slice(match.index + whole.length);
  }
  return out;
}

// --- rendering ----------------------------------------------------------------------------------

export interface ReportMarkdownProps {
  content: string;
  /** Citation ids ("S1", …) that resolve to a source; others render as plain text. */
  citable: ReadonlySet<string>;
  onCite?: (id: string) => void;
  className?: string;
}

function renderInline(nodes: Inline[], props: ReportMarkdownProps): ReactNode[] {
  return nodes.map((node, i) => {
    switch (node.kind) {
      case "text":
        return <Fragment key={i}>{node.text}</Fragment>;
      case "code":
        return (
          <code key={i} className="rounded bg-muted px-1 py-0.5 text-[0.85em]">
            {node.text}
          </code>
        );
      case "strong":
        return <strong key={i}>{renderInline(node.children, props)}</strong>;
      case "em":
        return <em key={i}>{renderInline(node.children, props)}</em>;
      case "link":
        return node.href ? (
          <a
            key={i}
            href={node.href}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="text-primary underline underline-offset-2 hover:no-underline"
          >
            {renderInline(node.children, props)}
          </a>
        ) : (
          <Fragment key={i}>{renderInline(node.children, props)}</Fragment>
        );
      case "cite":
        return props.citable.has(node.id) && props.onCite ? (
          <button
            key={i}
            type="button"
            onClick={() => props.onCite?.(node.id)}
            className="mx-0.5 rounded bg-accent px-1 align-baseline font-mono text-[0.8em] text-accent-foreground hover:bg-primary hover:text-primary-foreground focus-visible:outline-2 focus-visible:outline-ring"
            aria-label={`Show source ${node.id}`}
          >
            [{node.id}]
          </button>
        ) : (
          <Fragment key={i}>[{node.id}]</Fragment>
        );
    }
  });
}

const HEADING_CLASS = [
  "text-xl font-semibold",
  "text-lg font-semibold",
  "text-base font-semibold",
  "text-sm font-semibold",
  "text-sm font-medium",
  "text-sm font-medium text-muted-foreground",
];

const ALIGN_CLASS: Record<Exclude<Align, null>, string> = {
  left: "text-left",
  center: "text-center",
  right: "text-right",
};

function renderBlocks(blocks: Block[], props: ReportMarkdownProps): ReactNode[] {
  const inline = (text: string) => renderInline(parseInline(text), props);
  return blocks.map((block, i) => {
    switch (block.kind) {
      case "heading": {
        // The page owns <h1>; report headings start at <h2>.
        const level = Math.min(block.level + 1, 6);
        const Tag = `h${level}` as "h2" | "h3" | "h4" | "h5" | "h6";
        return (
          <Tag key={i} className={cn("mt-5 first:mt-0", HEADING_CLASS[block.level - 1])}>
            {inline(block.text)}
          </Tag>
        );
      }
      case "paragraph":
        return (
          <p key={i} className="leading-relaxed">
            {inline(block.text)}
          </p>
        );
      case "list": {
        const Tag = block.ordered ? "ol" : "ul";
        return (
          <Tag key={i} className={cn("space-y-1 pl-5", block.ordered ? "list-decimal" : "list-disc")}>
            {block.items.map((item, j) => (
              <li key={j} className="leading-relaxed">
                {inline(item)}
              </li>
            ))}
          </Tag>
        );
      }
      case "quote":
        return (
          <blockquote key={i} className="space-y-2 border-l-2 border-border pl-3 text-muted-foreground">
            {renderBlocks(block.blocks, props)}
          </blockquote>
        );
      case "table":
        return (
          <div key={i} className="overflow-x-auto">
            <table className="w-full border-collapse text-[13px]">
              <thead>
                <tr>
                  {block.header.map((cell, j) => (
                    <th
                      key={j}
                      scope="col"
                      className={cn(
                        "border-b px-2 py-1.5 text-left font-semibold",
                        block.align[j] && ALIGN_CLASS[block.align[j]!],
                      )}
                    >
                      {inline(cell)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {block.rows.map((row, r) => (
                  <tr key={r} className="border-b last:border-b-0">
                    {row.map((cell, j) => (
                      <td
                        key={j}
                        className={cn("px-2 py-1.5 align-top", block.align[j] && ALIGN_CLASS[block.align[j]!])}
                      >
                        {inline(cell)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      case "code":
        return (
          <pre key={i} className="overflow-x-auto rounded-md bg-muted p-3 text-[12px]">
            <code>{block.text}</code>
          </pre>
        );
      case "rule":
        return <hr key={i} className="border-border" />;
    }
  });
}

export function ReportMarkdown(props: ReportMarkdownProps) {
  return (
    <div className={cn("space-y-3 text-sm", props.className)}>
      {renderBlocks(parseBlocks(props.content), props)}
    </div>
  );
}
