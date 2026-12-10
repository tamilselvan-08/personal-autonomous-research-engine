"""A small parser for the safe Markdown subset PARE reports use, shared by the PDF and Word
exporters.

Blocks: headings, paragraphs, bullet and numbered lists, tables and blockquotes. Inline:
``**bold**``, ``*italic*`` / ``_italic_``, ```code```, ``[text](url)`` and backslash
escapes. Raw HTML is never interpreted: it stays literal text, and every exporter escapes
text for its own format. Only http(s) link targets are kept; any other link becomes text.
"""

import re
from dataclasses import dataclass, field

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_ESCAPABLE = set("\\`*_{}[]()#+-.!|>~<")


@dataclass(frozen=True)
class Span:
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    href: str | None = None


@dataclass
class Block:
    kind: str  # heading | paragraph | bullets | numbers | table | quote
    level: int = 0
    spans: list[Span] = field(default_factory=list)
    items: list[list[Span]] = field(default_factory=list)  # list items, or table rows
    header: list[list[Span]] = field(default_factory=list)  # table header cells
    rows: list[list[list[Span]]] = field(default_factory=list)  # table body cells


def safe_href(url: str) -> str | None:
    url = url.strip().strip("<>")
    if re.match(r"(?i)^https?://[^\s\"'<>]+$", url):
        return url.replace("%28", "(").replace("%29", ")")
    return None


def _find_close(text: str, start: int, marker: str) -> int:
    i = start
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text.startswith(marker, i):
            return i
        i += 1
    return -1


def inline(text: str, bold: bool = False, italic: bool = False) -> list[Span]:
    """Inline Markdown -> spans. Unclosed markers stay literal."""
    spans: list[Span] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            spans.append(Span("".join(buf), bold=bold, italic=italic))
            buf.clear()

    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text) and text[i + 1] in _ESCAPABLE:
            buf.append(text[i + 1])
            i += 2
            continue
        if ch == "`":
            end = text.find("`", i + 1)
            if end > i:
                flush()
                spans.append(Span(text[i + 1 : end], bold=bold, italic=italic, code=True))
                i = end + 1
                continue
        if text.startswith("**", i) or text.startswith("__", i):
            marker = text[i : i + 2]
            end = _find_close(text, i + 2, marker)
            if end > i + 2:
                flush()
                spans += inline(text[i + 2 : end], bold=True, italic=italic)
                i = end + 2
                continue
        if ch in "*_":
            end = _find_close(text, i + 1, ch)
            if end > i + 1 and not text[i + 1].isspace():
                flush()
                spans += inline(text[i + 1 : end], bold=bold, italic=True)
                i = end + 1
                continue
        if ch == "[":
            m = re.match(r"\[([^\]\n]*)\]\(\s*<?([^)\s>]*)>?\s*\)", text[i:])
            if m:
                flush()
                href = safe_href(m.group(2))
                label = "".join(s.text for s in inline(m.group(1))) or m.group(2)
                # A non-http link keeps only its text.
                spans.append(Span(label, bold=bold, italic=italic, href=href))
                i += m.end()
                continue
        buf.append(ch)
        i += 1
    flush()
    return spans


def _cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    cells, cur, i = [], [], 0
    while i < len(line):
        if line[i] == "\\" and i + 1 < len(line):
            cur.append(line[i : i + 2])
            i += 2
            continue
        if line[i] == "|":
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(line[i])
        i += 1
    cells.append("".join(cur).strip())
    return cells


def parse(markdown: str) -> list[Block]:
    lines = markdown.replace("\r\n", "\n").split("\n")
    blocks: list[Block] = []
    para: list[str] = []

    def end_para() -> None:
        if para:
            blocks.append(Block("paragraph", spans=inline(" ".join(para))))
            para.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            end_para()
            i += 1
            continue
        if m := _HEADING.match(line):
            end_para()
            blocks.append(Block("heading", level=len(m.group(1)), spans=inline(m.group(2))))
            i += 1
            continue
        if "|" in line and i + 1 < len(lines) and _TABLE_RULE.match(lines[i + 1]):
            end_para()
            header = [inline(c) for c in _cells(line)]
            rows: list[list[list[Span]]] = []
            i += 2
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                row = [inline(c) for c in _cells(lines[i])]
                row = (row + [[] for _ in header])[: len(header)]
                rows.append(row)
                i += 1
            blocks.append(Block("table", header=header, rows=rows))
            continue
        for kind, pattern in (("bullets", _BULLET), ("numbers", _NUMBERED)):
            if pattern.match(line):
                end_para()
                items: list[list[Span]] = []
                while i < len(lines) and (m := pattern.match(lines[i])):
                    items.append(inline(m.group(1)))
                    i += 1
                blocks.append(Block(kind, items=items))
                break
        else:
            if _QUOTE.match(line):
                end_para()
                quoted: list[str] = []
                while i < len(lines) and (m := _QUOTE.match(lines[i])):
                    quoted.append(m.group(1))
                    i += 1
                blocks.append(Block("quote", spans=inline(" ".join(quoted))))
                continue
            para.append(line.strip())
            i += 1
    end_para()
    return blocks
