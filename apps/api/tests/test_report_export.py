"""Report exports (PDF, Word, CSV, Markdown, JSON) on real PostgreSQL, plus the pure
escaping and filename rules behind them."""

import csv
import io
import json
import re
from datetime import UTC, datetime

import docx
import pytest

from app.export.markdown_blocks import Span, inline, parse, safe_href
from app.export.pdf import markup, render_pdf
from app.export.tabular import neutralise_cell
from app.services.report_export_service import filenames
from tests.ai_helpers import API
from tests.run_fakes import FakeFetcher
from tests.test_run_reports import URL1, claim, reply
from tests.test_runs_api import _execute, _start, sender  # noqa: F401 - sender is a fixture

NASTY_TITLE = '<script>alert(1)</script> & "Co"/../x'
FORMULA = '=HYPERLINK("http://evil.example/x","go")'


def _text(url: str) -> str:
    return (
        f"Main text of {url}. Acme raised 10 million dollars. "
        f"Evil Co lists its website as {FORMULA} and +1 more, see @x tag."
    )


@pytest.fixture
def finished(approved, auth_client, sender, adapter, ai, models, factory, settings):  # type: ignore[no-untyped-def]  # noqa: F811
    run_id = _start(auth_client, approved).json()["id"]
    adapter.script(
        "extract-model",
        [
            reply(
                claim("total_funding_usd", "10 million dollars", "Acme raised 10 million dollars"),
                claim("company_name", "@x tag", "see @x tag", entity="Acme"),
                claim("website", FORMULA, f"lists its website as {FORMULA}", entity="Evil Co"),
                claim("total_funding_usd", "+1", "and +1 more", entity="Evil Co"),
            ),
            reply(),
        ],
    )
    adapter.script(
        "report-model",
        [
            json.dumps(
                {
                    "title": NASTY_TITLE,
                    "executive_summary": "Acme raised 10 million dollars [S1].",
                    "key_takeaways": ["Acme raised 10 million dollars [S1]."],
                }
            )
        ],
    )
    assert _execute(factory, settings, run_id, ai=ai, fetcher=FakeFetcher(text_for=_text)) == (
        "completed"
    )
    return run_id


def _export(client, run_id: str, fmt: str):  # type: ignore[no-untyped-def]
    return client.get(f"{API}/runs/{run_id}/report/export", params={"format": fmt})


def _check_headers(response, ext: str) -> None:  # type: ignore[no-untyped-def]
    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    assert re.fullmatch(
        r'attachment; filename="pare-report-script-alert-1-script-co-x-\d{4}-\d\d-\d\d\.'
        + ext
        + r"\"; filename\*=UTF-8''pare-report-script-alert-1-script-co-x-\d{4}-\d\d-\d\d\."
        + ext,
        disposition,
    ), disposition
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


# --- each format ------------------------------------------------------------------------------


def test_markdown_export_is_the_stored_report(finished, auth_client) -> None:  # type: ignore[no-untyped-def]
    response = _export(auth_client, finished, "md")
    _check_headers(response, "md")
    assert response.headers["content-type"].startswith("text/markdown")
    stored = auth_client.get(f"{API}/runs/{finished}/report").json()["content_markdown"]
    assert response.content.decode("utf-8") == stored


def test_json_export_has_report_sources_and_claims(finished, auth_client) -> None:  # type: ignore[no-untyped-def]
    response = _export(auth_client, finished, "json")
    _check_headers(response, "json")
    data = response.json()
    assert data["format"] == "pare-report" and data["format_version"] == 1
    assert data["report"]["title"] == NASTY_TITLE
    assert data["report"]["prompt_version"] == "report-v3"
    assert [s["id"] for s in data["sources"]] == ["S1"] and data["sources"][0]["url"] == URL1
    values = {(c["entity"], c["field"]): c for c in data["claims"]}
    assert values[("Evil Co", "website")]["value"] == FORMULA  # raw value, not neutralised
    assert values[("Acme", "total_funding_usd")]["source_url"] == URL1
    assert values[("Acme", "total_funding_usd")]["citation"] == "S1"


def test_csv_export_neutralises_formulas(finished, auth_client) -> None:  # type: ignore[no-untyped-def]
    response = _export(auth_client, finished, "csv")
    _check_headers(response, "csv")
    assert response.headers["content-type"].startswith("text/csv")
    assert response.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    by_value = {r["value"] for r in rows}
    assert "'" + FORMULA in by_value and FORMULA not in by_value
    assert "'+1" in by_value and "'@x tag" in by_value
    assert "10 million dollars" in by_value  # ordinary values untouched
    assert all(not r[k].startswith(("=", "+", "-", "@")) for r in rows for k in r)
    assert rows[0].keys() == {
        "entity",
        "field",
        "value",
        "citation",
        "source_url",
        "source_title",
        "quote",
    }


def test_docx_export_has_headings_table_and_links(finished, auth_client) -> None:  # type: ignore[no-untyped-def]
    response = _export(auth_client, finished, "docx")
    _check_headers(response, "docx")
    document = docx.Document(io.BytesIO(response.content))
    headings = [p.text for p in document.paragraphs if p.style.name.startswith("Heading")]
    assert headings[:2] == [NASTY_TITLE, "Executive summary"]
    assert "Comparison table" in headings and "Sources" in headings
    assert len(document.tables) == 1  # two entities -> one comparison table
    header = [cell.text for cell in document.tables[0].rows[0].cells]
    assert header[0] == "Entity" and "total_funding_usd" in header
    links = [r.target_ref for r in document.part.rels.values() if r.is_external]
    assert links == [URL1]
    assert document.core_properties.title == NASTY_TITLE


def test_pdf_export_renders_escaped_text(finished, auth_client) -> None:  # type: ignore[no-untyped-def]
    response = _export(auth_client, finished, "pdf")
    _check_headers(response, "pdf")
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF") and response.content.rstrip().endswith(b"%%EOF")
    # reportlab raises on unknown tags like <script>: a rendered file proves the title and
    # every value were escaped before they reached its markup.


# --- access and errors ----------------------------------------------------------------------------


def test_export_is_owner_only_and_needs_a_report(
    approved,
    auth_client,
    other_client,
    client,
    sender,  # noqa: F811
) -> None:  # type: ignore[no-untyped-def]
    run_id = _start(auth_client, approved).json()["id"]  # queued: no report yet
    not_ready = _export(auth_client, run_id, "pdf")
    assert not_ready.status_code == 404
    assert not_ready.json()["error"]["code"] == "REPORT_NOT_READY"
    assert _export(other_client, run_id, "pdf").status_code == 404
    assert _export(client, run_id, "pdf").status_code == 401
    assert _export(auth_client, run_id, "exe").status_code == 422
    missing = auth_client.get(f"{API}/runs/{run_id}/report/export")
    assert missing.status_code == 422


# --- pure rules -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "ascii_name", "utf8_name"),
    [
        ("Bengaluru AI startups", "pare-report-bengaluru-ai-startups-2026-12-10.pdf", None),
        ('a/b\\c"d\r\ne', "pare-report-a-b-c-d-e-2026-12-10.pdf", None),
        (
            "Café 東京",
            "pare-report-cafe-2026-12-10.pdf",
            "pare-report-caf%C3%A9-%E6%9D%B1%E4%BA%AC",
        ),
        ("東京", "pare-report-report-2026-12-10.pdf", "pare-report-%E6%9D%B1%E4%BA%AC"),
        ("!!!", "pare-report-report-2026-12-10.pdf", None),
        ("x" * 200, f"pare-report-{'x' * 60}-2026-12-10.pdf", None),
    ],
)
def test_filenames_are_sanitised(title: str, ascii_name: str, utf8_name: str | None) -> None:
    got_ascii, got_utf8 = filenames(title, "2026-12-10", "pdf")
    assert got_ascii == ascii_name
    assert got_ascii.isascii() and not re.search(r'["\\/\r\n;]', got_ascii)
    assert not re.search(r"[^A-Za-z0-9%._~-]", got_utf8)  # fully percent-encoded
    if utf8_name:
        assert got_utf8.startswith(utf8_name)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("=1+1", "'=1+1"),
        ("+44 20", "'+44 20"),
        ("-2", "'-2"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tx", "'\tx"),
        ("\rx", "'\rx"),
        ("10 million", "10 million"),
        ("", ""),
        (None, ""),
    ],
)
def test_csv_cells_are_neutralised(value: object, expected: str) -> None:
    assert neutralise_cell(value) == expected


def test_pdf_markup_escapes_text_and_links() -> None:
    assert markup([Span("<script>alert(1)</script> & co")]) == (
        "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co"
    )
    linked = markup([Span("a<b", href="https://a.example/?x=1&y=2")])
    assert 'href="https://a.example/?x=1&amp;y=2"' in linked and "a&lt;b" in linked
    assert safe_href("javascript:alert(1)") is None
    assert safe_href('https://a.example/"><b>') is None
    assert safe_href("https://a.example/x%28y%29") == "https://a.example/x(y)"


def test_pdf_renders_unicode_and_hostile_markdown() -> None:
    md = (
        "# Title <b>bold?</b> & ₹ café\n\n## Section\n\n- **Bold** item [S1]\n"
        "- [x](javascript:alert(1)) and [ok](https://ok.example/)\n\n"
        "| A | B |\n| --- | --- |\n| <font> | `x` |\n"
    )
    pdf = render_pdf(md, title="<b>", created_at=datetime(2026, 12, 10, tzinfo=UTC))
    assert pdf.startswith(b"%PDF")


def test_markdown_blocks_parse_the_report_subset() -> None:
    blocks = parse(
        "# T\n\npara *it* **b** `c`\nmore\n\n- one\n- two [x](ftp://a)\n\n1. first\n\n"
        "> quoted\n\n| A | B \\| C |\n| --- | --- |\n| 1 | 2 |\n| 3 |\n"
    )
    assert [b.kind for b in blocks] == [
        "heading",
        "paragraph",
        "bullets",
        "numbers",
        "quote",
        "table",
    ]
    para = blocks[1].spans
    assert [(s.text, s.italic, s.bold, s.code) for s in para] == [
        ("para ", False, False, False),
        ("it", True, False, False),
        (" ", False, False, False),
        ("b", False, True, False),
        (" ", False, False, False),
        ("c", False, False, True),
        (" more", False, False, False),
    ]
    link = blocks[2].items[1][-1]
    assert link.text == "x" and link.href is None  # a non-http link keeps only its text
    table = blocks[5]
    assert [s.text for cell in table.header for s in cell] == ["A", "B | C"]
    assert len(table.rows) == 2 and table.rows[1][1] == []  # short rows are padded
    assert inline("<b>raw</b>")[0].text == "<b>raw</b>"  # HTML stays literal text
