"""Citation Guard: strict, never fixes. Shared URL cases are also run against the database
trigger in test_run_reports.py."""

import pytest

from app.domain.citation_guard import check_report, cited_numbers, encode_parens

CAPTURED = {
    1: ("https://news.example.com/acme", "https://www.news.example.com/acme"),
    2: ("https://en.example.org/wiki/Acme_(company)", None),
    4: ("http://acme.example.in/about", "http://acme.example.in/about/"),
}
SOURCES = (
    "## Sources\n\n"
    "- [S1] [Acme raises Series B](https://news.example.com/acme)\n"
    f"- [S2] [Acme company](https://en.example.org/wiki/Acme{encode_parens('_(company)')})\n"
    "- [S4] [About Acme](http://acme.example.in/about)"
)


def codes(body: str, *, sources: str = SOURCES, require: bool = True) -> list[str]:
    return [v.code for v in check_report(body, sources, CAPTURED, require_citation=require)]


def test_valid_report_passes() -> None:
    body = (
        "# Acme AI\n\n| Field | Value |\n|---|---|\n| Funding | 40 million dollars [S1] |\n"
        "Founded in 2021 [S2][S4]. See https://www.news.example.com/acme for the story."
    )
    assert codes(body) == []
    assert cited_numbers(body + SOURCES) == [1, 2, 4]


@pytest.mark.parametrize("token", ["[S3]", "[S9]", "[S12]"])
def test_unknown_citation_is_rejected(token: str) -> None:
    assert codes(f"Acme raised money {token}. Also [S1].") == ["UNRESOLVED_CITATION"]


@pytest.mark.parametrize(
    "token", ["[S0]", "[s1]", "[S 1]", "[S01]", "[S1, S2]", "[S1-3]", "(S1)", "[S1,S2]", "[ S1 ]"]
)
def test_malformed_citations_are_rejected(token: str) -> None:
    assert "MALFORMED_CITATION" in codes(f"Acme [S1] raised money {token}.")


@pytest.mark.parametrize(
    "body",
    [
        "Read more at https://evil.example.net/acme [S1].",
        "Read [the story](https://evil.example.net/acme) [S1].",
        "Read <https://evil.example.net/acme> [S1].",
        "Read www.evil.example.net/acme [S1].",
        'Read <a href="https://evil.example.net/acme">it</a> [S1].',
        "![chart](https://evil.example.net/x.png) [S1]",
        # Same host as a captured source but another page.
        "See https://news.example.com/other [S1].",
        # Captured URL with a different scheme.
        "See http://news.example.com/acme [S1].",
    ],
)
def test_uncaptured_urls_are_rejected(body: str) -> None:
    assert "UNCAPTURED_URL" in codes(body)


@pytest.mark.parametrize(
    "body",
    [
        "Click [here](javascript:alert(1)) [S1].",
        "![x](data:image/png;base64,AAAA) [S1]",
        "Mail [us](mailto:a@example.com) [S1].",
        "See [page](/relative/path) [S1].",
        'Link <a href="#top">top</a> [S1].',
    ],
)
def test_forbidden_links_are_rejected(body: str) -> None:
    assert "FORBIDDEN_LINK" in codes(body)


def test_captured_final_url_and_trailing_punctuation_pass() -> None:
    body = "Story: https://www.news.example.com/acme. About (http://acme.example.in/about/) [S4]."
    assert codes(body) == []


def test_parentheses_in_a_captured_url() -> None:
    body = f"[Acme](https://en.example.org/wiki/Acme{encode_parens('_(company)')}) [S2]."
    assert codes(body) == []


def test_a_citation_from_another_run_is_rejected() -> None:
    # [S3] exists in another run of the same task, but not in this run's captured set.
    assert codes("Acme [S3].") == ["UNRESOLVED_CITATION"]


def test_report_without_citations_is_rejected_when_there_are_findings() -> None:
    assert codes("Acme raised 40 million dollars.") == ["NO_CITATIONS"]
    assert codes("Nothing was verified.", require=False) == []


def test_sources_section_is_checked_too() -> None:
    bad_sources = SOURCES + "\n- [S7] [Evil](https://evil.example.net/)"
    assert sorted(codes("Acme [S1].", sources=bad_sources)) == [
        "UNCAPTURED_URL",
        "UNRESOLVED_CITATION",
    ]
