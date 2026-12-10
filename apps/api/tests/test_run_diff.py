"""The deterministic run-to-run diff and the change-summary guard (pure, no database)."""

from app.domain import run_diff
from app.domain.citation_guard import check_change_summary
from app.domain.run_diff import ClaimRow, SourceRow


def _s(n: int, url: str, h: str = "h", title: str | None = None) -> SourceRow:
    return SourceRow(n, url, None, title, h)


def test_sources_are_matched_by_normalised_url() -> None:
    latest = [_s(1, "https://A.example/page/", "h1"), _s(2, "https://new.example/", "x")]
    previous = [_s(1, "https://a.example/page#top", "h0"), _s(2, "https://gone.example/", "y")]
    diff = run_diff.compute(latest, previous, [], [])
    assert diff["new_sources"] == [{"id": "S2", "title": "https://new.example/"}]
    assert diff["removed_sources"] == [{"id": "P2", "title": "https://gone.example/"}]
    assert diff["changed_sources"] == [
        {"id": "S1", "previous_id": "P1", "title": "https://A.example/page/"}
    ]
    assert diff["counts"]["new_sources"] == 1


def test_values_are_compared_by_entity_and_field() -> None:
    latest = [
        ClaimRow("Acme", "Funding", "12 million", 3),
        ClaimRow("Beta", "funding", "5 million", 1),
        ClaimRow("Gamma", "funding", "1 million", 2),
    ]
    previous = [
        ClaimRow(" acme ", "funding", "10 million", 4),
        ClaimRow("Beta", "funding", "5  MILLION", 2),  # same value, other spacing and case
        ClaimRow("Delta", "funding", "7 million", 1),
    ]
    diff = run_diff.compute([], [], latest, previous)
    assert diff["changed_values"] == [
        {
            "entity": "Acme",
            "field": "Funding",
            "value": "12 million",
            "id": "S3",
            "previous_value": "10 million",
            "previous_id": "P4",
        }
    ]
    assert diff["new_values"] == [
        {"entity": "Gamma", "field": "funding", "value": "1 million", "id": "S2"}
    ]
    assert diff["removed_values"] == [
        {"entity": "Delta", "field": "funding", "previous_value": "7 million", "previous_id": "P1"}
    ]
    assert run_diff.cited_ids(diff) == ({2, 3}, {1, 4})


def test_lists_are_capped_but_counted() -> None:
    latest = [_s(n, f"https://e.example/{n}") for n in range(1, 61)]
    diff = run_diff.compute(latest, [], [], [])
    assert len(diff["new_sources"]) == run_diff.MAX_ITEMS
    assert diff["counts"]["new_sources"] == 60
    assert run_diff.is_empty(run_diff.compute([], [], [], [])) is True


def test_change_guard() -> None:
    ok = check_change_summary(["Funding rose [S1][P2].", "One new source [S3]."], {1, 3}, {2})
    assert ok == []
    codes = {
        v.code
        for v in check_change_summary(
            [
                "No citation here.",
                "Unknown [S9] and [P7].",
                "Bad id [S 1].",
                "A link https://evil.example [S1].",
                "[click](javascript:alert(1)) [S1]",
            ],
            {1},
            {2},
        )
    }
    assert codes == {
        "UNCITED_FINDING",
        "UNRESOLVED_CITATION",
        "MALFORMED_CITATION",
        "FORBIDDEN_LINK",
    }
