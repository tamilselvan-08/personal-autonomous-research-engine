"""PARE's standard report layout (report-v2): the same sections, in the same order, for
every model.

The model writes only the executive summary and the key findings. PARE builds the
comparison table and the gaps section itself from verified claims, so the layout never
depends on which provider wrote the report. The Citation Guard checks the assembled body.

Claim values and entity names come from web pages, so table text is neutralised: no
brackets or parentheses (a value like "(S1 series)" would look like a malformed citation),
no link schemes or ``www.`` (they would be uncaptured links), and Markdown table and
emphasis characters are escaped.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

MAX_TABLE_ROWS = 50
MAX_CELL_CHARS = 160
MAX_GAP_ENTITIES = 20

NO_FINDINGS_SUMMARY = (
    "No value could be verified against a captured source, so this report has no findings."
)

_SCHEME = re.compile(r"(?i)\b[a-z][a-z0-9+.\-]*://")
_WWW = re.compile(r"(?i)(?<![\w.])www\.")
_DANGEROUS = re.compile(r"(?i)\b(javascript|vbscript|data|file)\s*:")
_BRACKETS = re.compile(r"[\[\]()<>{}]")
_ESCAPE = re.compile(r"([\\|*_`#~])")
_CITATION = re.compile(r"\[S[1-9][0-9]*\]")


def plain_text(value: str, limit: int = MAX_CELL_CHARS) -> str:
    """Untrusted text made safe for one line of the report (a table cell or a list item)."""
    text = " ".join(str(value).split())
    text = _SCHEME.sub("", text)
    text = _WWW.sub("", text)
    text = _DANGEROUS.sub(r"\1 -", text)
    text = _BRACKETS.sub(" ", text)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return _ESCAPE.sub(r"\\\1", text) or "—"


def _one_line(text: str) -> str:
    text = " ".join(text.split())
    return re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", text)


def _entities(claims: Iterable[Mapping[str, Any]]) -> list[str]:
    seen: dict[str, None] = {}
    for c in claims:
        seen.setdefault(str(c["entity"]), None)
    return list(seen)


def _cells(claims: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """(entity, field) -> distinct (value, citation) pairs, in claim order."""
    out: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for c in claims:
        pair = (str(c["value"]), str(c["source"]))
        values = out.setdefault((str(c["entity"]), str(c["field"])), [])
        if pair not in values:
            values.append(pair)
    return out


def _cell(values: list[tuple[str, str]]) -> str:
    merged: dict[str, list[str]] = {}
    for value, source in values:
        merged.setdefault(plain_text(value, 80), []).append(source)
    parts = [f"{text} " + "".join(f"[{s}]" for s in sources) for text, sources in merged.items()]
    return "; ".join(parts)


def comparison_table(claims: Sequence[Mapping[str, Any]], fields: Sequence[str]) -> str | None:
    """A table of entities by requested fields, or None when fewer than two entities."""
    entities = _entities(claims)
    if len(entities) < 2 or not fields:
        return None
    cells = _cells(claims)
    header = "| Entity | " + " | ".join(plain_text(f, 60) for f in fields) + " |"
    rule = "|" + " --- |" * (len(fields) + 1)
    rows = [
        "| "
        + plain_text(entity, 80)
        + " | "
        + " | ".join(_cell(cells.get((entity, f), [])) or "—" for f in fields)
        + " |"
        for entity in entities[:MAX_TABLE_ROWS]
    ]
    table = "\n".join([header, rule, *rows])
    hidden = len(entities) - MAX_TABLE_ROWS
    if hidden > 0:
        table += f"\n\n{hidden} more entities are in the CSV and JSON exports."
    return table


def gaps(
    claims: Sequence[Mapping[str, Any]], fields: Sequence[str], counts: Mapping[str, int]
) -> str:
    lines: list[str] = []
    found = {str(c["field"]) for c in claims}
    missing_everywhere = [f for f in fields if f not in found]
    if missing_everywhere:
        listed = ", ".join(plain_text(f, 60) for f in missing_everywhere)
        lines.append(f"- Not found for any entity: {listed}")
    entities = _entities(claims)
    if entities:
        cells = _cells(claims)
        partial = [
            (entity, [f for f in fields if f in found and (entity, f) not in cells])
            for entity in entities
        ]
        partial = [(e, missing) for e, missing in partial if missing]
        for entity, missing in partial[:MAX_GAP_ENTITIES]:
            lines.append(
                f"- {plain_text(entity, 80)}: no verified "
                + ", ".join(plain_text(f, 60) for f in missing)
            )
        if len(partial) > MAX_GAP_ENTITIES:
            lines.append(f"- {len(partial) - MAX_GAP_ENTITIES} more entities have missing fields.")
    unsupported = int(counts.get("unsupported", 0))
    if unsupported:
        noun = "value was" if unsupported == 1 else "values were"
        lines.append(
            f"- {unsupported} {noun} found but couldn't be matched word for word to their "
            "page, so they were left out."
        )
    failed = int(counts.get("extraction_failed", 0))
    if failed:
        noun = "page" if failed == 1 else "pages"
        lines.append(f"- {failed} {noun} could not be read by the extractor.")
    return "\n".join(lines) if lines else "None: every requested field has a verified value."


def compose_body(
    *,
    executive_summary: str,
    key_takeaways: Sequence[str],
    claims: Sequence[Mapping[str, Any]],
    fields: Sequence[str],
    counts: Mapping[str, int],
) -> str:
    """The report body (without the title and Sources, which PARE adds around it)."""
    takeaways = [_one_line(t) for t in key_takeaways if t.strip()]
    parts = [
        "## Executive summary",
        " ".join(executive_summary.split()) or NO_FINDINGS_SUMMARY,
        "## Key takeaways",
        "\n".join(f"- {t}" for t in takeaways) if takeaways else "None.",
    ]
    table = comparison_table(claims, fields)
    if table:
        parts += ["## Comparison table", table]
    parts += ["## Gaps and unsupported claims", gaps(claims, fields, counts)]
    return "\n\n".join(parts)


def no_findings_body(fields: Sequence[str], counts: Mapping[str, int]) -> str:
    return compose_body(
        executive_summary=NO_FINDINGS_SUMMARY,
        key_takeaways=[],
        claims=[],
        fields=fields,
        counts=counts,
    )


def uncited_takeaways(key_takeaways: Sequence[str]) -> list[str]:
    """Key takeaways without a citation id: each takeaway must cite its sources."""
    return [t for t in key_takeaways if t.strip() and not _CITATION.search(t)]


def entity_count(claims: Iterable[Mapping[str, Any]]) -> int:
    return len(_entities(claims))


def shows_comparison_table(claims: Sequence[Mapping[str, Any]], fields: Sequence[str]) -> bool:
    """Whether the body will contain the comparison table (the prompt tells the model so)."""
    return comparison_table(claims, fields) is not None
