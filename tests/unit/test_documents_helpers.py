import pytest

from jobkb.core.errors import UnprocessableError
from jobkb.modules.documents.repository import escape_like
from jobkb.modules.documents.router import _content_disposition
from jobkb.modules.documents.service import normalize_tags, sanitize_filename


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("resume.pdf", "resume.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\jane\\Desktop\\Résumé final.docx", "Résumé final.docx"),
        ("/absolute/path/cv.pdf", "cv.pdf"),
        ("evil\x00name\r\n.pdf", "evilname.pdf"),
        ("...", "upload"),
        ("", "upload"),
        (None, "upload"),
        ("a" * 300 + ".pdf", "a" * 255),
    ],
)
def test_sanitize_filename(raw: str | None, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_tags_are_normalised_and_deduplicated_in_order() -> None:
    assert normalize_tags(["Backend", " backend ", "Remote  First", "python,Go", ""]) == [
        "backend",
        "remote first",
        "python",
        "go",
    ]


def test_too_many_tags_are_rejected() -> None:
    with pytest.raises(UnprocessableError, match="at most 20 tags"):
        normalize_tags([f"tag-{index}" for index in range(21)])


def test_overlong_tag_is_rejected() -> None:
    with pytest.raises(UnprocessableError, match="at most 50 characters"):
        normalize_tags(["x" * 51])


def test_like_wildcards_in_user_input_are_escaped() -> None:
    assert escape_like("100%_done\\") == "100\\%\\_done\\\\"


def test_content_disposition_is_always_an_attachment_with_a_safe_fallback() -> None:
    header = _content_disposition('Résumé "final".pdf')

    assert header.startswith("attachment; ")
    assert 'filename="Rsum _final_.pdf"' in header
    assert "filename*=UTF-8''R%C3%A9sum%C3%A9%20%22final%22.pdf" in header


def test_content_disposition_survives_a_fully_non_ascii_name() -> None:
    header = _content_disposition("履歴書")

    assert 'filename="download"' in header
    assert "filename*=UTF-8''%E5%B1%A5%E6%AD%B4%E6%9B%B8" in header
