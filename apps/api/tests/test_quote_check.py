"""Verbatim-quote check: a value is kept only if its quote is word for word in the source."""

import pytest

from app.domain.quote_check import check_claim, normalize
from app.models.enums import ClaimStatus

SOURCE = (
    "Acme AI, a Bengaluru-based startup, said on Tuesday it had raised\n"
    "40 million dollars in a Series B round. The company was founded in 2021 by "
    "Priya Example. It is the ﬁrst AI ﬁrm in its district."
)
FIELDS = {"total_funding_usd", "founded_year", "company_name"}


def check(field: str, value: str, quote: str):  # type: ignore[no-untyped-def]
    return check_claim(
        field_name=field, value=value, quote=quote, source_text=SOURCE, allowed_fields=FIELDS
    )


@pytest.mark.parametrize(
    ("field", "value", "quote"),
    [
        ("total_funding_usd", "40 million dollars", "it had raised 40 million dollars"),
        # Line break in the page, single space in the quote.
        ("total_funding_usd", "40 million", "said on Tuesday it had raised 40 million dollars"),
        # NBSP in the page, plain spaces (and extra spaces) in the quote.
        ("founded_year", "2021", "The company was founded in   2021 by Priya Example."),
        # The value is matched case-insensitively within the quote.
        ("total_funding_usd", "40 Million Dollars", "raised 40 million dollars"),
        ("company_name", "Acme AI", "Acme AI, a Bengaluru-based startup"),
    ],
)
def test_supported(field: str, value: str, quote: str) -> None:
    result = check(field, value, quote)
    assert result.status is ClaimStatus.SUPPORTED and result.reason is None


def test_nfkc_ligature_in_the_page_matches_plain_letters() -> None:
    result = check("company_name", "first AI firm", "It is the first AI firm")
    assert result.status is ClaimStatus.SUPPORTED and result.reason is None


@pytest.mark.parametrize(
    ("field", "value", "quote", "reason"),
    [
        (
            "total_funding_usd",
            "40 million",
            "It had raised 40 million dollars",
            "QUOTE_NOT_IN_SOURCE",
        ),
        ("total_funding_usd", "40 million", "Acme raised $40M in Series B", "QUOTE_NOT_IN_SOURCE"),
        (
            "total_funding_usd",
            "40 million",
            "raised 40 million ... Series B",
            "QUOTE_NOT_IN_SOURCE",
        ),
        ("total_funding_usd", "50 million", "raised 40 million dollars", "VALUE_NOT_IN_QUOTE"),
        ("total_funding_usd", "40000000", "raised 40 million dollars", "VALUE_NOT_IN_QUOTE"),
        ("ceo_salary", "1", "founded in 2021", "UNKNOWN_FIELD"),
        ("founded_year", "  ", "founded in 2021", "EMPTY_VALUE"),
        ("founded_year", "2021", "   ", "EMPTY_QUOTE"),
    ],
)
def test_unsupported(field: str, value: str, quote: str, reason: str) -> None:
    result = check(field, value, quote)
    assert result.status is ClaimStatus.UNSUPPORTED and result.reason == reason


def test_normalize() -> None:
    assert normalize("  a  b\n\tc  ") == "a b c"
    assert normalize("ﬁ") == "fi"
