"""What changed between two completed runs of the same task (pure, no AI, no database).

Sources are matched by normalised final URL (falling back to the URL); verified values by
(entity, field), with values compared case- and whitespace-insensitively. Ids are per run:
``S<n>`` is a source of the latest run and ``P<n>`` a source of the previous run. Every item in
the diff carries the id of the source that supports it, so anything written from the diff
can be checked against those ids.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

MAX_ITEMS = 50
KINDS = (
    "new_sources",
    "removed_sources",
    "changed_sources",
    "new_values",
    "changed_values",
    "removed_values",
)


@dataclass(frozen=True)
class SourceRow:
    number: int
    url: str
    final_url: str | None
    title: str | None
    content_hash: str | None


@dataclass(frozen=True)
class ClaimRow:
    entity: str
    field: str
    value: str
    number: int


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _title(s: SourceRow) -> str:
    return (s.title or "").strip()[:200] or (s.final_url or s.url)[:200]


def _by_url(sources: list[SourceRow]) -> dict[str, SourceRow]:
    out: dict[str, SourceRow] = {}
    for s in sorted(sources, key=lambda r: r.number):
        out.setdefault(normalize_url(s.final_url or s.url), s)
    return out


def _by_key(claims: list[ClaimRow]) -> dict[tuple[str, str], dict[str, tuple[str, int]]]:
    """(entity, field) -> normalised value -> (value as written, lowest citation number)."""
    out: dict[tuple[str, str], dict[str, tuple[str, int]]] = {}
    for c in sorted(claims, key=lambda r: r.number):
        values = out.setdefault((_norm(c.entity), _norm(c.field)), {})
        values.setdefault(_norm(c.value), (c.value.strip(), c.number))
    return out


def _labels(claims: list[ClaimRow]) -> dict[tuple[str, str], tuple[str, str]]:
    out: dict[tuple[str, str], tuple[str, str]] = {}
    for c in sorted(claims, key=lambda r: r.number):
        out.setdefault((_norm(c.entity), _norm(c.field)), (c.entity.strip(), c.field.strip()))
    return out


def _joined(values: dict[str, tuple[str, int]]) -> tuple[str, int]:
    items = sorted(values.values(), key=lambda v: v[1])
    return "; ".join(v for v, _ in items)[:300], items[0][1]


def compute(
    latest_sources: list[SourceRow],
    previous_sources: list[SourceRow],
    latest_claims: list[ClaimRow],
    previous_claims: list[ClaimRow],
) -> dict[str, Any]:
    """The diff as JSON-ready data: one list per kind (at most MAX_ITEMS each) and counts."""
    lists: dict[str, list[dict[str, Any]]] = {k: [] for k in KINDS}

    now, before = _by_url(latest_sources), _by_url(previous_sources)
    for url, s in now.items():
        old = before.get(url)
        if old is None:
            lists["new_sources"].append({"id": f"S{s.number}", "title": _title(s)})
        elif s.content_hash and old.content_hash and s.content_hash != old.content_hash:
            lists["changed_sources"].append(
                {"id": f"S{s.number}", "previous_id": f"P{old.number}", "title": _title(s)}
            )
    for url, s in before.items():
        if url not in now:
            lists["removed_sources"].append({"id": f"P{s.number}", "title": _title(s)})

    cur, prev = _by_key(latest_claims), _by_key(previous_claims)
    labels = {**_labels(previous_claims), **_labels(latest_claims)}
    for key in sorted(set(cur) | set(prev)):
        entity, field = labels[key]
        if key not in prev:
            value, n = _joined(cur[key])
            lists["new_values"].append(
                {"entity": entity, "field": field, "value": value, "id": f"S{n}"}
            )
        elif key not in cur:
            value, n = _joined(prev[key])
            lists["removed_values"].append(
                {"entity": entity, "field": field, "previous_value": value, "previous_id": f"P{n}"}
            )
        elif set(cur[key]) != set(prev[key]):
            value, n = _joined(cur[key])
            old_value, old_n = _joined(prev[key])
            lists["changed_values"].append(
                {
                    "entity": entity,
                    "field": field,
                    "value": value,
                    "id": f"S{n}",
                    "previous_value": old_value,
                    "previous_id": f"P{old_n}",
                }
            )

    counts = {k: len(v) for k, v in lists.items()}
    return {"counts": counts, **{k: v[:MAX_ITEMS] for k, v in lists.items()}}


def is_empty(diff: dict[str, Any]) -> bool:
    return not any(diff["counts"].values())


def cited_ids(diff: dict[str, Any]) -> tuple[set[int], set[int]]:
    """The latest-run (S) and previous-run (P) citation numbers the diff mentions."""
    latest: set[int] = set()
    previous: set[int] = set()
    for kind in KINDS:
        for item in diff.get(kind, []):
            for key in ("id", "previous_id"):
                ref = item.get(key)
                if isinstance(ref, str) and ref[1:].isdigit():
                    (latest if ref[0] == "S" else previous).add(int(ref[1:]))
    return latest, previous
