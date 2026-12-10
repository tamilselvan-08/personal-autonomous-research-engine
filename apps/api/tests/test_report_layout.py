"""The standard report layout (report-v2): pure layout rules, and a full run on PostgreSQL
where PARE builds the comparison table and gaps around the model's summary and findings."""

import json
import re

from app.domain import report_layout
from app.domain.citation_guard import check_report
from app.services.report_prompt import REPORT_PROMPT_VERSION, ReportDraft, build_report_prompt
from tests.run_fakes import FakeFetcher
from tests.test_run_reports import (
    _prompts,
    _report,
    _run,
    _state,
    claim,
    draft,
    reply,
)

FIELDS = ["company_name", "website", "total_funding_usd", "founded_year"]


def c(entity: str, field: str, value: str, source: str = "S1") -> dict:
    return {"entity": entity, "field": field, "value": value, "quote": value, "source": source}


def _sections(body: str) -> list[str]:
    return [line[3:] for line in body.splitlines() if line.startswith("## ")]


# --- pure layout ----------------------------------------------------------------------------------


def test_sections_are_fixed_and_in_order() -> None:
    claims = [c("Acme", "website", "acme.example"), c("Beta", "website", "beta.example", "S2")]
    body = report_layout.compose_body(
        executive_summary="Two companies were found [S1][S2].",
        key_findings=["- Acme's site is acme.example [S1].", "Beta's site is beta.example [S2]."],
        claims=claims,
        fields=FIELDS,
        counts={"unsupported": 3, "extraction_failed": 1},
    )
    assert _sections(body) == [
        "Executive summary",
        "Key findings",
        "Comparison table",
        "Gaps and unsupported claims",
    ]
    assert "- Acme's site is acme.example [S1]." in body  # the model's bullet is not doubled
    assert "| Entity | company\\_name | website | total\\_funding\\_usd | founded\\_year |" in body
    assert "| Acme | — | acme.example [S1] | — | — |" in body
    assert (
        "- Not found for any entity: company\\_name, total\\_funding\\_usd, founded\\_year" in body
    )
    assert "3 values were found but couldn't be matched word for word" in body
    assert "1 page could not be read by the extractor." in body


def test_table_only_with_two_or_more_entities() -> None:
    one = [c("Acme", "website", "acme.example"), c("Acme", "founded_year", "2019")]
    body = report_layout.compose_body(
        executive_summary="Acme [S1].",
        key_findings=["Acme [S1]."],
        claims=one,
        fields=FIELDS,
        counts={},
    )
    assert "Comparison table" not in _sections(body)
    assert report_layout.comparison_table(one, FIELDS) is None


def test_several_values_are_merged_with_their_citations() -> None:
    claims = [
        c("Acme", "founded_year", "2019", "S1"),
        c("Acme", "founded_year", "2019", "S3"),
        c("Acme", "founded_year", "2018", "S2"),
        c("Beta", "founded_year", "2020", "S2"),
    ]
    table = report_layout.comparison_table(claims, ["founded_year"])
    assert table is not None
    assert "| Acme | 2019 [S1][S3]; 2018 [S2] |" in table


def test_untrusted_values_cannot_break_the_table_or_the_guard() -> None:
    nasty = [
        c("Acme | Inc", "website", "https://www.acme.example/about?x=1"),
        c("Beta\nCorp", "website", "(S1 series) [S9] **bold** <b>x</b> javascript:alert(1)", "S2"),
        c("Gamma", "website", "www.gamma.example | col", "S2"),
    ]
    table = report_layout.comparison_table(nasty, ["website"])
    assert table is not None
    rows = table.splitlines()
    assert all(len(re.findall(r"(?<!\\)\|", row)) == 3 for row in rows)  # 2 columns
    assert "acme.example/about?x=1 [S1]" in table
    assert "https://" not in table and "www." not in table
    assert "[S9]" not in table and "(S1" not in table and "<b>" not in table
    assert "javascript:" not in table and "\\*\\*bold\\*\\*" in table
    captured = {1: ("https://site1.example.com/a", None), 2: ("https://site2.example.com/b", None)}
    assert check_report(table, "", captured, require_citation=True) == []


def test_long_cells_and_many_entities_are_capped() -> None:
    claims = [c(f"Company {i}", "website", "x" * 500) for i in range(60)]
    table = report_layout.comparison_table(claims, ["website"])
    assert table is not None
    assert table.count("\n| Company") == report_layout.MAX_TABLE_ROWS
    assert "10 more entities are in the CSV and JSON exports." in table
    assert max(len(line) for line in table.splitlines()) < 200


def test_no_findings_body_uses_the_same_layout() -> None:
    body = report_layout.no_findings_body(FIELDS, {"unsupported": 1})
    assert _sections(body) == ["Executive summary", "Key findings", "Gaps and unsupported claims"]
    assert report_layout.NO_FINDINGS_SUMMARY in body
    assert "1 value was found but couldn't be matched" in body


def test_uncited_findings_are_listed() -> None:
    assert report_layout.uncited_findings(["Has one [S2].", "Has none.", " "]) == ["Has none."]


def test_prompt_v2_asks_for_structured_parts_only() -> None:
    assert REPORT_PROMPT_VERSION == "report-v2"
    prompt = build_report_prompt(objective="o", fields=FIELDS, findings=[], sources=[])
    system = prompt.messages[0].content
    assert '"executive_summary"' in system and '"key_findings"' in system
    assert "NO URLs" in system and "PARE adds the comparison table" in system
    parsed = ReportDraft.model_validate(
        {"title": "T", "executive_summary": "S [S1].", "key_findings": ["F [S1]."]}
    )
    assert parsed.key_findings == ["F [S1]."]


# --- a full run -----------------------------------------------------------------------------------


def _two_company_text(url: str) -> str:
    return (
        f"Main text of {url}. Acme raised 10 million dollars. "
        "Beta Labs raised 4 million dollars and was founded in 2019."
    )


def test_run_report_has_the_standard_layout_with_a_table(
    approved, adapter, ai, models, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    adapter.script(
        "extract-model",
        [
            reply(
                claim("total_funding_usd", "10 million dollars", "Acme raised 10 million dollars"),
                claim(
                    "total_funding_usd",
                    "4 million dollars",
                    "Beta Labs raised 4 million dollars",
                    entity="Beta Labs",
                ),
                claim("founded_year", "2019", "was founded in 2019", entity="Beta Labs"),
                claim("website", "acme.example", "Its website is acme.example"),  # not on page
            ),
            reply(),
        ],
    )
    adapter.script(
        "report-model",
        [
            json.dumps(
                {
                    "title": "Two AI startups",
                    "executive_summary": "Acme and Beta Labs raised money [S1].",
                    "key_findings": [
                        "Acme raised 10 million dollars [S1].",
                        "Beta Labs was founded in 2019 [S1].",
                    ],
                }
            )
        ],
    )
    run, _, outcome = _run(
        factory, settings, approved, ai, fetcher=FakeFetcher(text_for=_two_company_text)
    )
    assert outcome == "completed"
    report = _report(factory, run.id)
    assert report is not None and report.prompt_version == "report-v2"
    md = report.content_markdown
    assert [line for line in md.splitlines() if line.startswith("#")] == [
        "# Two AI startups",
        "## Executive summary",
        "## Key findings",
        "## Comparison table",
        "## Gaps and unsupported claims",
        "## Sources",
    ]
    # The approved plan asks for company_name, website and total_funding_usd.
    assert "| Entity | company\\_name | website | total\\_funding\\_usd |" in md
    assert "| Acme | — | — | 10 million dollars [S1] |" in md
    assert "| Beta Labs | — | — | 4 million dollars [S1] |" in md
    assert "- Not found for any entity: company\\_name, website" in md
    # founded_year isn't a plan field and the website quote isn't on the page.
    assert "2 values were found but couldn't be matched word for word" in md
    # The model was asked for parts, never for the table or gaps.
    system = _prompts(adapter, "report-model")[0][0].content
    assert "key_findings" in system


def test_uncited_key_finding_is_rejected_then_retried(
    approved, adapter, ai, models, factory, settings
) -> None:  # type: ignore[no-untyped-def]
    adapter.script(
        "extract-model",
        [
            reply(
                claim("total_funding_usd", "10 million dollars", "Acme raised 10 million dollars")
            ),
            reply(),
        ],
    )
    uncited = json.dumps(
        {
            "title": "T",
            "executive_summary": "Acme raised 10 million dollars [S1].",
            "key_findings": ["Acme raised 10 million dollars [S1].", "Acme is great."],
        }
    )
    adapter.script("report-model", [uncited, draft("Acme raised 10 million dollars [S1].")])
    run, _, outcome = _run(factory, settings, approved, ai)
    assert outcome == "completed"
    done, _ = _state(factory, run.id)
    assert done.checkpoint["format"]["rejections"] == [
        [{"code": "UNCITED_FINDING", "detail": "Acme is great."}]
    ]
    assert "Acme is great" not in _report(factory, run.id).content_markdown
