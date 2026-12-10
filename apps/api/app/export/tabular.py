"""Report -> CSV and JSON.

CSV cells that a spreadsheet would run as a formula (starting with ``=``, ``+``, ``-``,
``@``, tab or carriage return) get a leading apostrophe, so a value taken from a web page
can never execute in Excel, LibreOffice or Google Sheets. The file starts with a UTF-8 BOM
so Excel reads non-ASCII text correctly.
"""

import csv
import io
import json
from collections.abc import Mapping, Sequence
from typing import Any

CSV_COLUMNS = (
    "entity",
    "field",
    "value",
    "citation",
    "source_url",
    "source_title",
    "quote",
)
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def neutralise_cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text.startswith(_FORMULA_START):
        return "'" + text
    return text


def render_csv(claims: Sequence[Mapping[str, Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for claim in claims:
        writer.writerow([neutralise_cell(claim.get(column)) for column in CSV_COLUMNS])
    return ("﻿" + out.getvalue()).encode("utf-8")


def render_json(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str).encode("utf-8")
