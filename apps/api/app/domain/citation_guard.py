"""Citation Guard: decides whether a report may be saved (CLAUDE.md item 4).

Strict and read-only: it lists violations and never fixes anything. A report passes only if
- every citation is canonical ``[Sn]`` (n >= 1, no leading zero) and n is a captured source
  of *this* run;
- every link (markdown link or image, <autolink>, raw http(s):// or www. URL, HTML href/src)
  is exactly the ``url`` or ``final_url`` of a captured source of this run. Any other scheme
  (javascript:, data:, mailto:, relative links, ...) is forbidden;
- the body cites at least one source when there are supported claims to report.

The database trigger ``reports_citation_guard`` (migration 0009) re-checks the core rules on
insert. This guard is stricter, so anything it accepts the trigger accepts too.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

CANONICAL = re.compile(r"\[S([1-9][0-9]*)\]")
# Anything that looks like a citation: (S1) [s1] [S 1] [S01] [S1, S2] [S1-3] [S0] ...
_CITATION_LIKE = re.compile(r"[\[(]\s*[Ss]\s*[0-9][^\])\n]{0,40}[\])]")
_MD_LINK = re.compile(r"!?\[[^\]\n]*\]\(\s*<?([^)\s>]*)>?(?:\s+[\"'][^\"'\n]*[\"'])?\s*\)")
_AUTOLINK = re.compile(r"<([A-Za-z][A-Za-z0-9+.\-]*:[^>\s]*)>")
_HTML_ATTR = re.compile(r"(?i)\b(?:href|src)\s*=\s*[\"']?([^\"'\s>]+)")
# Same character class as the SQL trigger, then trailing sentence punctuation trimmed.
_RAW_URL = re.compile(r"(?i)https?://[^\s<>()\[\]\"'`]+")
_WWW = re.compile(r"(?i)(?<![/\w.@-])www\.[^\s<>()\[\]\"'`]+")
_DANGEROUS_SCHEME = re.compile(r"(?i)\b(?:javascript|vbscript|data|file)\s*:")
_TRAILING = ".,;:!?"


@dataclass(frozen=True)
class Violation:
    # UNRESOLVED_CITATION, MALFORMED_CITATION, UNCAPTURED_URL, FORBIDDEN_LINK, NO_CITATIONS
    # (and UNCITED_FINDING, added by the report writer step for report key takeaways)
    code: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail[:200]}


def decode_parens(url: str) -> str:
    return url.replace("%28", "(").replace("%29", ")")


def encode_parens(url: str) -> str:
    """How PARE writes captured URLs into Markdown: parentheses percent-encoded, so a link
    target never ends early."""
    return url.replace("(", "%28").replace(")", "%29")


def cited_numbers(markdown: str) -> list[int]:
    return sorted({int(n) for n in CANONICAL.findall(markdown)})


def _links(markdown: str) -> list[str]:
    found: list[str] = []
    found += _MD_LINK.findall(markdown)
    found += _AUTOLINK.findall(markdown)
    found += _HTML_ATTR.findall(markdown)
    found += [m.rstrip(_TRAILING) for m in _RAW_URL.findall(markdown)]
    found += [m.rstrip(_TRAILING) for m in _WWW.findall(markdown)]
    return found


def check_report(
    body: str,
    sources_section: str,
    captured: Mapping[int, tuple[str, str | None]],
    *,
    require_citation: bool,
) -> list[Violation]:
    """``captured`` maps citation number -> (url, final_url) for this run's captured sources."""
    text = f"{body}\n\n{sources_section}"
    violations: list[Violation] = []

    for token in _CITATION_LIKE.findall(text):
        if not CANONICAL.fullmatch(token):
            violations.append(Violation("MALFORMED_CITATION", token))
    for number in cited_numbers(text):
        if number not in captured:
            violations.append(Violation("UNRESOLVED_CITATION", f"[S{number}]"))

    allowed = {u for pair in captured.values() for u in pair if u}
    seen: set[str] = set()
    for link in _links(text):
        if link in seen:
            continue
        seen.add(link)
        lowered = link.lower()
        if lowered.startswith(("http://", "https://")):
            if decode_parens(link) not in allowed:
                violations.append(Violation("UNCAPTURED_URL", link))
        elif lowered.startswith("www."):
            violations.append(Violation("UNCAPTURED_URL", link))
        else:
            violations.append(Violation("FORBIDDEN_LINK", link or "(empty link)"))
    for match in _DANGEROUS_SCHEME.findall(text):
        violations.append(Violation("FORBIDDEN_LINK", match))

    if require_citation and not CANONICAL.search(body):
        violations.append(Violation("NO_CITATIONS", "the report cites no source"))
    # De-duplicate while keeping order.
    unique: dict[tuple[str, str], Violation] = {}
    for v in violations:
        unique.setdefault((v.code, v.detail), v)
    return list(unique.values())


# --- run-to-run change summaries ----------------------------------------------------------------

CHANGE_ID = re.compile(r"\[([SP])([1-9][0-9]*)\]")
_CHANGE_LIKE = re.compile(r"[\[(]\s*[SsPp]\s*[0-9][^\])\n]{0,40}[\])]")


def check_change_summary(lines: list[str], latest: set[int], previous: set[int]) -> list[Violation]:
    """Each line of a change summary must cite at least one id, ``[Sn]`` for a source of the
    latest run and ``[Pn]`` for a source of the previous run, and only ids the diff names.
    No links of any kind are allowed."""
    violations: list[Violation] = []
    for line in lines:
        for token in _CHANGE_LIKE.findall(line):
            if not CHANGE_ID.fullmatch(token):
                violations.append(Violation("MALFORMED_CITATION", token))
        ids = CHANGE_ID.findall(line)
        for kind, number in ids:
            if int(number) not in (latest if kind == "S" else previous):
                violations.append(Violation("UNRESOLVED_CITATION", f"[{kind}{number}]"))
        if not ids:
            violations.append(Violation("UNCITED_FINDING", line[:200]))
        for link in _links(line):
            violations.append(Violation("FORBIDDEN_LINK", link or "(empty link)"))
        for match in _DANGEROUS_SCHEME.findall(line):
            violations.append(Violation("FORBIDDEN_LINK", match))
    unique: dict[tuple[str, str], Violation] = {}
    for v in violations:
        unique.setdefault((v.code, v.detail), v)
    return list(unique.values())
