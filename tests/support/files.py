"""Synthetic documents for tests. Nothing here is, or should ever be, real personal data."""

import io
from collections.abc import Sequence

import docx
from fpdf import FPDF

PDF_TYPE = "application/pdf"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_pdf(*pages: str) -> bytes:
    """A real PDF with one page per argument (an empty string gives a blank page)."""
    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    for page in pages or ("",):
        pdf.add_page()
        if page:
            pdf.multi_cell(w=0, text=page)
    return bytes(pdf.output())


def make_docx(paragraphs: Sequence[str] = (), table: Sequence[Sequence[str]] = ()) -> bytes:
    document = docx.Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    if table:
        grid = document.add_table(rows=len(table), cols=len(table[0]))
        for row_index, row in enumerate(table):
            for column_index, value in enumerate(row):
                grid.cell(row_index, column_index).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
