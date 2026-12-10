"""Report -> PDF with reportlab.

reportlab's Paragraph takes a small HTML-like markup, so every piece of report text is
HTML-escaped before it is placed in markup. Links are emitted only for http(s) targets,
with the href escaped too. A Unicode TrueType font is used when one is available
(``PDF_FONT_PATH``, DejaVu Sans, Arial); otherwise reportlab's bundled Vera.
"""

import io
import logging
import os
from collections.abc import Sequence
from datetime import datetime
from html import escape
from pathlib import Path

import reportlab
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.export.markdown_blocks import Span, parse

_FONT_CANDIDATES: Sequence[tuple[str, str]] = (
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ),
    ("/usr/share/fonts/TTF/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("/Library/Fonts/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"),
)
_registered: tuple[str, str] | None = None
logger = logging.getLogger("pare.export")


def _fonts(font_path: str | None) -> tuple[str, str]:
    """(regular, bold) font names, registered once per process."""
    global _registered
    if _registered:
        return _registered
    candidates: list[tuple[str, str]] = []
    if font_path:
        bold = font_path.replace(".ttf", "-Bold.ttf")
        candidates.append((font_path, bold if os.path.exists(bold) else font_path))
    candidates += list(_FONT_CANDIDATES)
    vera = Path(reportlab.__file__).parent / "fonts"
    candidates.append((str(vera / "Vera.ttf"), str(vera / "VeraBd.ttf")))
    for regular, bold in candidates:
        if os.path.exists(regular) and os.path.exists(bold):
            try:
                pdfmetrics.registerFont(TTFont("PareSans", regular))
                pdfmetrics.registerFont(TTFont("PareSans-Bold", bold))
                pdfmetrics.registerFontFamily(
                    "PareSans",
                    normal="PareSans",
                    bold="PareSans-Bold",
                    italic="PareSans",
                    boldItalic="PareSans-Bold",
                )
                _registered = ("PareSans", "PareSans-Bold")
                return _registered
            except Exception:  # noqa: BLE001 - a broken font file: try the next one
                logger.warning("pdf font could not be loaded", extra={"path": regular})
    _registered = ("Helvetica", "Helvetica-Bold")
    return _registered


def markup(spans: Sequence[Span]) -> str:
    """Spans -> reportlab paragraph markup, with all text HTML-escaped."""
    out: list[str] = []
    for s in spans:
        text = escape(s.text, quote=False)
        if s.code:
            text = f'<font face="Courier">{text}</font>'
        if s.italic:
            text = f"<i>{text}</i>"
        if s.bold:
            text = f"<b>{text}</b>"
        if s.href:
            text = f'<link href="{escape(s.href, quote=True)}" color="#1a1a1a"><u>{text}</u></link>'
        out.append(text)
    return "".join(out) or "&nbsp;"


def _styles(regular: str, bold: str) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    body = ParagraphStyle(
        "PareBody",
        parent=base["BodyText"],
        fontName=regular,
        fontSize=10,
        leading=14,
        alignment=TA_LEFT,
        spaceAfter=6,
    )
    return {
        "body": body,
        "cell": ParagraphStyle("PareCell", parent=body, fontSize=8, leading=10, spaceAfter=0),
        "head": ParagraphStyle(
            "PareHead", parent=body, fontName=bold, fontSize=8, leading=10, spaceAfter=0
        ),
        "quote": ParagraphStyle(
            "PareQuote", parent=body, leftIndent=12, textColor=colors.HexColor("#555555")
        ),
        **{
            f"h{level}": ParagraphStyle(
                f"PareH{level}",
                parent=body,
                fontName=bold,
                fontSize=size,
                leading=size * 1.25,
                spaceBefore=10 if level > 1 else 0,
                spaceAfter=6,
            )
            for level, size in ((1, 18), (2, 13), (3, 11), (4, 10), (5, 10), (6, 10))
        },
    }


def render_pdf(
    markdown: str, *, title: str, created_at: datetime, font_path: str | None = None
) -> bytes:
    regular, bold = _fonts(font_path)
    st = _styles(regular, bold)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title[:200],
        author="PARE",
        subject="PARE research report",
        creator="PARE",
    )
    width = doc.width
    story: list = []
    for block in parse(markdown):
        if block.kind == "heading":
            story.append(Paragraph(markup(block.spans), st[f"h{min(block.level, 6)}"]))
        elif block.kind == "paragraph":
            story.append(Paragraph(markup(block.spans), st["body"]))
        elif block.kind == "quote":
            story.append(Paragraph(markup(block.spans), st["quote"]))
        elif block.kind in ("bullets", "numbers"):
            items = [ListItem(Paragraph(markup(item), st["body"])) for item in block.items]
            story.append(
                ListFlowable(
                    items,
                    bulletType="bullet" if block.kind == "bullets" else "1",
                    start="•" if block.kind == "bullets" else 1,
                    leftIndent=14,
                    bulletFontName=regular,
                    bulletFontSize=9,
                )
            )
            story.append(Spacer(1, 4))
        elif block.kind == "table":
            columns = max(len(block.header), 1)
            data = [[Paragraph(markup(c), st["head"]) for c in block.header]]
            data += [[Paragraph(markup(c), st["cell"]) for c in row] for row in block.rows]
            table = Table(data, colWidths=[width / columns] * columns, repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cccccc")),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f2f2f2")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            story += [table, Spacer(1, 8)]

    stamp = created_at.strftime("%Y-%m-%d")

    def footer(canvas, document) -> None:  # type: ignore[no-untyped-def]
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(
            document.leftMargin, 10 * mm, f"PARE report · {stamp} · page {document.page}"
        )
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
