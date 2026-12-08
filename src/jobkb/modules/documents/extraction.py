"""Plain-text extraction from uploaded documents.

Agents work with text, not PDFs. Extracting once at upload time means a resume's
content can be served instantly and without the agent needing any parsing tools.
"""

import io
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from jobkb.modules.documents.models import ExtractionStatus

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 1_000_000

_PDF_TYPES = frozenset({"application/pdf", "application/x-pdf"})
_DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_TEXT_EXTENSIONS = frozenset(
    {".txt", ".md", ".markdown", ".rst", ".tex", ".csv", ".json", ".yaml", ".yml", ".html", ".htm"}
)
_TEXT_TYPES = frozenset({"application/json", "application/x-yaml", "application/x-tex"})


@dataclass(frozen=True)
class Extraction:
    status: ExtractionStatus
    text: str | None = None


def _clean(text: str) -> str:
    # Postgres text columns cannot hold NUL, and PDFs occasionally contain them.
    text = text.replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)  # trailing whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)  # runs of blank lines
    return text.strip()[:MAX_TEXT_CHARS]


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_docx(data: bytes) -> str:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    parts: list[str] = []
    # iter_inner_content yields paragraphs and tables in reading order, which
    # matters for resumes that lay out sections in tables.
    for block in Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Paragraph):
            parts.append(block.text)
        elif isinstance(block, Table):
            for row in block.rows:
                cells: list[str] = []
                for cell in row.cells:
                    # Merged cells are reported once per spanned column.
                    if cell.text and (not cells or cells[-1] != cell.text):
                        cells.append(cell.text)
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _is_docx(data: bytes, content_type: str, extension: str) -> bool:
    if not data.startswith(b"PK"):
        return False
    if content_type == _DOCX_TYPE or extension == ".docx":
        return True
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "word/document.xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


def extract_text(data: bytes, content_type: str, filename: str) -> Extraction:
    """Extract text, never raising: a document we cannot read is still stored."""
    content_type = content_type.split(";")[0].strip().lower()
    extension = PurePosixPath(filename).suffix.lower()

    try:
        # Trust the file's own signature over what the client claims it is.
        if data.startswith(b"%PDF-") or content_type in _PDF_TYPES or extension == ".pdf":
            text = _extract_pdf(data)
        elif _is_docx(data, content_type, extension) or extension == ".docx":
            text = _extract_docx(data)
        elif (
            content_type.startswith("text/")
            or content_type in _TEXT_TYPES
            or extension in _TEXT_EXTENSIONS
        ):
            text = data.decode("utf-8-sig", errors="replace")
        else:
            return Extraction(ExtractionStatus.UNSUPPORTED)
    except Exception:
        # Parsers raise a wide range of errors on malformed files.
        logger.warning("text extraction failed", extra={"upload_filename": filename}, exc_info=True)
        return Extraction(ExtractionStatus.FAILED)

    text = _clean(text)
    if not text:
        return Extraction(ExtractionStatus.EMPTY)
    return Extraction(ExtractionStatus.OK, text)
