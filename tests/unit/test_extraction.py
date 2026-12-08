import pytest

from jobkb.modules.documents.extraction import MAX_TEXT_CHARS, extract_text
from jobkb.modules.documents.models import ExtractionStatus
from tests.support.files import DOCX_TYPE, PDF_TYPE, make_docx, make_pdf


def test_pdf_text_is_extracted_page_by_page() -> None:
    data = make_pdf("Jane Doe\nSenior Backend Engineer", "Experience: Acme Corp 2021-2026")

    result = extract_text(data, PDF_TYPE, "resume.pdf")

    assert result.status is ExtractionStatus.OK
    assert result.text is not None
    assert "Jane Doe" in result.text
    assert "Senior Backend Engineer" in result.text
    assert result.text.index("Jane Doe") < result.text.index("Acme Corp")


def test_pdf_is_recognised_by_its_signature_not_the_claimed_type() -> None:
    data = make_pdf("Signature wins")

    result = extract_text(data, "application/octet-stream", "upload.bin")

    assert result.status is ExtractionStatus.OK
    assert result.text == "Signature wins"


def test_pdf_without_text_is_reported_as_empty() -> None:
    result = extract_text(make_pdf(""), PDF_TYPE, "scan.pdf")

    assert result.status is ExtractionStatus.EMPTY
    assert result.text is None


def test_corrupt_pdf_fails_without_raising() -> None:
    result = extract_text(b"%PDF-1.7\nthis is not really a pdf", PDF_TYPE, "broken.pdf")

    assert result.status is ExtractionStatus.FAILED
    assert result.text is None


def test_docx_paragraphs_and_tables_are_extracted_in_reading_order() -> None:
    data = make_docx(
        paragraphs=["Jane Doe", "Skills"],
        table=[["Python", "8 years"], ["Postgres", "6 years"]],
    )

    result = extract_text(data, DOCX_TYPE, "resume.docx")

    assert result.status is ExtractionStatus.OK
    assert result.text == "Jane Doe\nSkills\nPython | 8 years\nPostgres | 6 years"


def test_docx_is_recognised_without_type_or_extension() -> None:
    data = make_docx(paragraphs=["Detected by content"])

    result = extract_text(data, "application/octet-stream", "upload")

    assert result.status is ExtractionStatus.OK
    assert result.text == "Detected by content"


def test_other_zip_files_are_not_mistaken_for_docx() -> None:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("notes.txt", "hello")

    result = extract_text(buffer.getvalue(), "application/zip", "archive.zip")

    assert result.status is ExtractionStatus.UNSUPPORTED


@pytest.mark.parametrize(
    ("content_type", "filename"),
    [
        ("text/plain", "cover-letter.txt"),
        ("text/markdown", "cover-letter.md"),
        ("application/octet-stream", "cover-letter.md"),
        ("application/json", "facts.json"),
    ],
)
def test_plain_text_formats_are_decoded(content_type: str, filename: str) -> None:
    result = extract_text("Dear {{company}},\n\nI am writing…".encode(), content_type, filename)

    assert result.status is ExtractionStatus.OK
    assert result.text == "Dear {{company}},\n\nI am writing…"


def test_text_is_normalised_for_storage() -> None:
    raw = b"\xef\xbb\xbfLine one  \r\nLine two\x00\r\n\r\n\r\n\r\nLine three\n\n"

    result = extract_text(raw, "text/plain", "notes.txt")

    # No BOM, no NUL (Postgres rejects it), unix newlines, no trailing spaces,
    # at most one blank line in a row.
    assert result.text == "Line one\nLine two\n\nLine three"


def test_undecodable_bytes_do_not_fail_the_upload() -> None:
    result = extract_text(b"caf\xe9 society", "text/plain", "latin1.txt")

    assert result.status is ExtractionStatus.OK
    assert result.text == "caf\ufffd society"


def test_very_long_text_is_capped() -> None:
    result = extract_text(b"a" * (MAX_TEXT_CHARS + 500), "text/plain", "huge.txt")

    assert result.text is not None
    assert len(result.text) == MAX_TEXT_CHARS


@pytest.mark.parametrize(
    ("data", "content_type", "filename"),
    [
        (b"\x89PNG\r\n\x1a\n....", "image/png", "headshot.png"),
        (b"\x00\x01\x02", "application/octet-stream", "mystery.bin"),
    ],
)
def test_unsupported_formats_are_stored_without_text(
    data: bytes, content_type: str, filename: str
) -> None:
    result = extract_text(data, content_type, filename)

    assert result.status is ExtractionStatus.UNSUPPORTED
    assert result.text is None
