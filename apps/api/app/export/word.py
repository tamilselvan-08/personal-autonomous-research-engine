"""Report -> Word (.docx) with python-docx. Text is set as run text (never parsed as XML),
tables become real Word tables, and only http(s) links become hyperlinks."""

import io
from collections.abc import Sequence
from datetime import datetime

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from app.export.markdown_blocks import Span, parse

# Characters XML 1.0 can't hold (control characters from web pages) are dropped.
_XML_BAD = dict.fromkeys(i for i in range(32) if i not in (9, 10, 13))


def _clean(text: str) -> str:
    return text.translate(_XML_BAD)


def _hyperlink(paragraph: Paragraph, span: Span, href: str) -> None:
    part = paragraph.part
    rel_id = part.relate_to(href, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rel_id)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    props.append(underline)
    if span.bold:
        props.append(OxmlElement("w:b"))
    run.append(props)
    text = OxmlElement("w:t")
    text.text = _clean(span.text)
    text.set(qn("xml:space"), "preserve")
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def _spans(paragraph: Paragraph, spans: Sequence[Span]) -> None:
    for span in spans:
        if span.href:
            _hyperlink(paragraph, span, span.href)
            continue
        run = paragraph.add_run(_clean(span.text))
        run.bold = span.bold or None
        run.italic = span.italic or None
        if span.code:
            run.font.name = "Consolas"
            run.font.highlight_color = WD_COLOR_INDEX.GRAY_25


def render_docx(markdown: str, *, title: str, created_at: datetime) -> bytes:
    document = Document()
    props = document.core_properties
    props.title = _clean(title)[:255]
    props.author = "PARE"
    props.subject = "PARE research report"
    props.created = created_at
    document.styles["Normal"].font.size = Pt(10.5)

    for block in parse(markdown):
        if block.kind == "heading":
            _spans(document.add_heading(level=min(block.level, 4)), block.spans)
        elif block.kind == "paragraph":
            _spans(document.add_paragraph(), block.spans)
        elif block.kind == "quote":
            _spans(document.add_paragraph(style="Quote"), block.spans)
        elif block.kind in ("bullets", "numbers"):
            style = "List Bullet" if block.kind == "bullets" else "List Number"
            for item in block.items:
                _spans(document.add_paragraph(style=style), item)
        elif block.kind == "table":
            columns = max(len(block.header), 1)
            table = document.add_table(rows=1, cols=columns)
            table.style = "Table Grid"
            for cell, spans in zip(table.rows[0].cells, block.header, strict=False):
                paragraph = cell.paragraphs[0]
                _spans(paragraph, [Span(s.text, bold=True, href=s.href) for s in spans])
            for row in block.rows:
                cells = table.add_row().cells
                for cell, spans in zip(cells, row, strict=False):
                    _spans(cell.paragraphs[0], spans)
            document.add_paragraph()

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
