"""Verbatim-quote check for extracted values (the extraction decision in CLAUDE.md item 3).

The extractor model proposes each value with a quote from the page. Code keeps the value
only if the quote appears word for word in that captured source's text and the value
appears in the quote. Only whitespace and Unicode compatibility forms are normalised
(NFKC; any run of whitespace, including NBSP and newlines, becomes one space). The quote
must match the page case-sensitively; the value is matched case-insensitively within the
quote ("40 Million" in "raised 40 million"). Code never rewrites a value: it is kept as
given or marked unsupported with a reason.
"""

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

from app.models.enums import ClaimStatus

_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", text)).strip()


@dataclass(frozen=True)
class ClaimCheck:
    status: ClaimStatus
    reason: str | None = None


def check_claim(
    *,
    field_name: str,
    value: str,
    quote: str,
    source_text: str,
    allowed_fields: Collection[str],
) -> ClaimCheck:
    if field_name not in allowed_fields:
        return ClaimCheck(ClaimStatus.UNSUPPORTED, "UNKNOWN_FIELD")
    norm_value, norm_quote = normalize(value), normalize(quote)
    if not norm_value:
        return ClaimCheck(ClaimStatus.UNSUPPORTED, "EMPTY_VALUE")
    if not norm_quote:
        return ClaimCheck(ClaimStatus.UNSUPPORTED, "EMPTY_QUOTE")
    if norm_quote not in normalize(source_text):
        return ClaimCheck(ClaimStatus.UNSUPPORTED, "QUOTE_NOT_IN_SOURCE")
    if norm_value.casefold() not in norm_quote.casefold():
        return ClaimCheck(ClaimStatus.UNSUPPORTED, "VALUE_NOT_IN_QUOTE")
    return ClaimCheck(ClaimStatus.SUPPORTED)
