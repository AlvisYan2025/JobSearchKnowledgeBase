import hashlib
import uuid
from pathlib import Path

from httpx import AsyncClient

from jobkb.core.security import Scope
from tests.integration.conftest import Actor, ActorFactory
from tests.support.files import DOCX_TYPE, PDF_TYPE, make_docx, make_pdf

RESUME_TEXT = "Jane Doe\nSenior Backend Engineer\nPython, Postgres, AWS"


async def upload(
    client: AsyncClient,
    actor: Actor,
    *,
    kind: str = "resume",
    filename: str = "resume.pdf",
    content: bytes | None = None,
    content_type: str = PDF_TYPE,
    headers: dict[str, str] | None = None,
    **fields: str | list[str],
) -> dict[str, object]:
    response = await client.post(
        "/v1/documents",
        headers={**actor.headers, **(headers or {})},
        files={"file": (filename, content or make_pdf(RESUME_TEXT), content_type)},
        data={"kind": kind, **fields},
    )
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def stored_files(blob_root: Path) -> list[Path]:
    return [path for path in blob_root.rglob("*") if path.is_file()] if blob_root.exists() else []


# --- upload ---------------------------------------------------------------------


async def test_upload_creates_document_with_first_version_and_extracted_text(
    client: AsyncClient, owner: Actor
) -> None:
    pdf = make_pdf(RESUME_TEXT)

    document = await upload(
        client,
        owner,
        content=pdf,
        title="Backend resume",
        description="Tailored for platform roles",
        tags=["Backend", "python, AWS"],
        primary="true",
    )

    assert document["kind"] == "resume"
    assert document["title"] == "Backend resume"
    assert document["description"] == "Tailored for platform roles"
    assert document["tags"] == ["backend", "python", "aws"]
    assert document["is_primary"] is True
    assert document["archived_at"] is None
    version = document["latest_version"]
    assert isinstance(version, dict)
    assert version["version_number"] == 1
    assert version["filename"] == "resume.pdf"
    assert version["content_type"] == PDF_TYPE
    assert version["size_bytes"] == len(pdf)
    assert version["sha256"] == hashlib.sha256(pdf).hexdigest()
    assert version["extraction_status"] == "ok"

    text = await client.get(f"/v1/documents/{document['id']}/text", headers=owner.headers)
    assert text.status_code == 200
    body = text.json()
    assert body["text"] == RESUME_TEXT
    assert body["char_count"] == len(RESUME_TEXT)
    assert body["version_number"] == 1
    assert body["title"] == "Backend resume"


async def test_title_defaults_to_the_file_name(client: AsyncClient, owner: Actor) -> None:
    document = await upload(client, owner, filename="Jane Doe - Resume 2026.pdf")

    assert document["title"] == "Jane Doe - Resume 2026"


async def test_docx_and_plain_text_uploads_are_readable_as_text(
    client: AsyncClient, owner: Actor
) -> None:
    docx_doc = await upload(
        client,
        owner,
        kind="cover_letter_template",
        filename="template.docx",
        content=make_docx(paragraphs=["Dear {{hiring_manager}},", "I am excited to apply."]),
        content_type=DOCX_TYPE,
    )
    md_doc = await upload(
        client,
        owner,
        kind="cover_letter_template",
        filename="short.md",
        content=b"# Short template\n\nHello {{company}}.",
        content_type="text/markdown",
    )

    docx_text = await client.get(f"/v1/documents/{docx_doc['id']}/text", headers=owner.headers)
    md_text = await client.get(f"/v1/documents/{md_doc['id']}/text", headers=owner.headers)

    assert docx_text.json()["text"] == "Dear {{hiring_manager}},\nI am excited to apply."
    assert md_text.json()["text"] == "# Short template\n\nHello {{company}}."


async def test_file_without_extractable_text_is_stored_and_says_so(
    client: AsyncClient, owner: Actor
) -> None:
    document = await upload(
        client,
        owner,
        kind="portfolio",
        filename="headshot.png",
        content=b"\x89PNG\r\n\x1a\n" + b"\x00" * 64,
        content_type="image/png",
    )

    text = await client.get(f"/v1/documents/{document['id']}/text", headers=owner.headers)

    assert text.status_code == 200
    assert text.json()["extraction_status"] == "unsupported"
    assert text.json()["text"] is None
    assert text.json()["char_count"] == 0


async def test_empty_file_is_rejected_and_nothing_is_stored(
    client: AsyncClient, owner: Actor, blob_root: Path
) -> None:
    response = await client.post(
        "/v1/documents",
        headers=owner.headers,
        files={"file": ("empty.pdf", b"", PDF_TYPE)},
        data={"kind": "resume"},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "empty_file"
    listing = await client.get("/v1/documents", headers=owner.headers)
    assert listing.json()["items"] == []
    assert stored_files(blob_root) == []


async def test_unknown_kind_is_rejected(client: AsyncClient, owner: Actor) -> None:
    response = await client.post(
        "/v1/documents",
        headers=owner.headers,
        files={"file": ("x.pdf", b"data", PDF_TYPE)},
        data={"kind": "diary"},
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "body.kind"


# --- download -------------------------------------------------------------------


async def test_download_returns_the_exact_bytes_with_safe_headers(
    client: AsyncClient, owner: Actor
) -> None:
    pdf = make_pdf(RESUME_TEXT)
    document = await upload(client, owner, content=pdf, filename="Résumé (final).pdf")

    response = await client.get(f"/v1/documents/{document['id']}/download", headers=owner.headers)

    assert response.status_code == 200
    assert response.content == pdf
    assert response.headers["content-type"] == PDF_TYPE
    assert response.headers["content-length"] == str(len(pdf))
    assert response.headers["etag"] == f'"{hashlib.sha256(pdf).hexdigest()}"'
    assert response.headers["x-content-type-options"] == "nosniff"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert "filename*=UTF-8''R%C3%A9sum%C3%A9%20%28final%29.pdf" in disposition


async def test_download_url_is_not_offered_by_the_filesystem_backend(
    client: AsyncClient, owner: Actor
) -> None:
    document = await upload(client, owner)

    response = await client.get(
        f"/v1/documents/{document['id']}/download-url", headers=owner.headers
    )

    assert response.status_code == 501
    assert response.json()["code"] == "presigned_urls_unsupported"


async def test_missing_file_in_storage_is_reported_not_crashed(
    client: AsyncClient, owner: Actor, blob_root: Path
) -> None:
    document = await upload(client, owner)
    for path in stored_files(blob_root):
        path.unlink()

    response = await client.get(f"/v1/documents/{document['id']}/download", headers=owner.headers)

    assert response.status_code == 503
    assert response.json()["code"] == "blob_missing"


# --- versions -------------------------------------------------------------------


async def test_new_version_becomes_current_and_old_versions_stay_available(
    client: AsyncClient, owner: Actor
) -> None:
    first_pdf = make_pdf("Version one content")
    second_pdf = make_pdf("Version two content")
    document = await upload(client, owner, content=first_pdf, filename="v1.pdf")
    document_id = document["id"]

    response = await client.post(
        f"/v1/documents/{document_id}/versions",
        headers=owner.headers,
        files={"file": ("v2.pdf", second_pdf, PDF_TYPE)},
        data={"notes": "Added the AWS project"},
    )

    assert response.status_code == 201
    updated = response.json()
    assert updated["id"] == document_id
    assert updated["latest_version"]["version_number"] == 2
    assert updated["latest_version"]["notes"] == "Added the AWS project"
    assert updated["updated_at"] > str(document["updated_at"])

    versions = await client.get(f"/v1/documents/{document_id}/versions", headers=owner.headers)
    assert [v["version_number"] for v in versions.json()] == [2, 1]
    assert [v["filename"] for v in versions.json()] == ["v2.pdf", "v1.pdf"]

    latest_text = await client.get(f"/v1/documents/{document_id}/text", headers=owner.headers)
    old_text = await client.get(
        f"/v1/documents/{document_id}/text", headers=owner.headers, params={"version": 1}
    )
    assert latest_text.json()["text"] == "Version two content"
    assert old_text.json()["text"] == "Version one content"

    latest_file = await client.get(f"/v1/documents/{document_id}/download", headers=owner.headers)
    old_file = await client.get(
        f"/v1/documents/{document_id}/download", headers=owner.headers, params={"version": 1}
    )
    assert latest_file.content == second_pdf
    assert old_file.content == first_pdf


async def test_identical_reupload_does_not_create_a_version(
    client: AsyncClient, owner: Actor, blob_root: Path
) -> None:
    pdf = make_pdf(RESUME_TEXT)
    document = await upload(client, owner, content=pdf)

    response = await client.post(
        f"/v1/documents/{document['id']}/versions",
        headers=owner.headers,
        files={"file": ("same.pdf", pdf, PDF_TYPE)},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "duplicate_content"
    assert response.json()["version_number"] == 1
    versions = await client.get(f"/v1/documents/{document['id']}/versions", headers=owner.headers)
    assert len(versions.json()) == 1
    assert len(stored_files(blob_root)) == 1


async def test_unknown_version_is_not_found(client: AsyncClient, owner: Actor) -> None:
    document = await upload(client, owner)

    response = await client.get(
        f"/v1/documents/{document['id']}/text", headers=owner.headers, params={"version": 7}
    )

    assert response.status_code == 404


# --- primary flag ---------------------------------------------------------------


async def test_only_one_primary_document_per_kind(client: AsyncClient, owner: Actor) -> None:
    first = await upload(client, owner, title="General resume", primary="true")
    second = await upload(
        client, owner, title="Backend resume", content=make_pdf("other"), primary="true"
    )
    cover = await upload(
        client,
        owner,
        kind="cover_letter_template",
        filename="t.md",
        content=b"Dear team",
        content_type="text/markdown",
        primary="true",
    )

    primaries = await client.get("/v1/documents", headers=owner.headers, params={"primary": "true"})
    by_kind = {item["kind"]: item["id"] for item in primaries.json()["items"]}
    assert by_kind == {"resume": second["id"], "cover_letter_template": cover["id"]}

    # Promoting the first again demotes the second.
    promoted = await client.patch(
        f"/v1/documents/{first['id']}", headers=owner.headers, json={"is_primary": True}
    )
    assert promoted.status_code == 200
    assert promoted.json()["is_primary"] is True

    primary_resume = await client.get(
        "/v1/documents", headers=owner.headers, params={"primary": "true", "kind": "resume"}
    )
    assert [item["id"] for item in primary_resume.json()["items"]] == [first["id"]]


# --- listing --------------------------------------------------------------------


async def test_list_filters_by_kind_tag_and_search(client: AsyncClient, owner: Actor) -> None:
    backend = await upload(
        client, owner, title="Backend resume", tags=["backend", "python"], content=make_pdf("a")
    )
    data = await upload(
        client, owner, title="Data resume", tags=["data", "python"], content=make_pdf("b")
    )
    letter = await upload(
        client,
        owner,
        kind="cover_letter_template",
        title="Generic 100% letter",
        description="For backend roles",
        filename="l.md",
        content=b"Dear team",
        content_type="text/markdown",
    )

    async def ids(**params: str) -> list[str]:
        response = await client.get("/v1/documents", headers=owner.headers, params=params)
        assert response.status_code == 200
        return [item["id"] for item in response.json()["items"]]

    assert await ids() == [letter["id"], data["id"], backend["id"]]  # newest first
    assert await ids(kind="resume") == [data["id"], backend["id"]]
    assert await ids(tag="python") == [data["id"], backend["id"]]
    assert await ids(tag="BACKEND") == [backend["id"]]
    assert await ids(q="backend") == [letter["id"], backend["id"]]  # title or description
    assert await ids(q="100%") == [letter["id"]]
    assert await ids(q="%") == [letter["id"]]  # a literal percent sign, not a wildcard
    assert await ids(kind="transcript") == []


async def test_list_paginates(client: AsyncClient, owner: Actor) -> None:
    created = [
        (await upload(client, owner, title=f"Doc {i}", content=make_pdf(f"doc {i}")))["id"]
        for i in range(5)
    ]

    first = (await client.get("/v1/documents", headers=owner.headers, params={"limit": 2})).json()
    second = (
        await client.get(
            "/v1/documents",
            headers=owner.headers,
            params={"limit": 2, "cursor": first["next_cursor"]},
        )
    ).json()
    third = (
        await client.get(
            "/v1/documents",
            headers=owner.headers,
            params={"limit": 2, "cursor": second["next_cursor"]},
        )
    ).json()

    seen = [item["id"] for page in (first, second, third) for item in page["items"]]
    assert seen == list(reversed(created))
    assert third["next_cursor"] is None


# --- update, archive, delete ----------------------------------------------------


async def test_patch_changes_only_the_fields_sent(client: AsyncClient, owner: Actor) -> None:
    document = await upload(client, owner, title="Old title", description="Keep me", tags=["keep"])

    response = await client.patch(
        f"/v1/documents/{document['id']}", headers=owner.headers, json={"title": "New title"}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "New title"
    assert body["description"] == "Keep me"
    assert body["tags"] == ["keep"]

    cleared = await client.patch(
        f"/v1/documents/{document['id']}",
        headers=owner.headers,
        json={"description": None, "tags": []},
    )
    assert cleared.json()["description"] is None
    assert cleared.json()["tags"] == []

    unknown = await client.patch(
        f"/v1/documents/{document['id']}", headers=owner.headers, json={"kind": "other"}
    )
    assert unknown.status_code == 422


async def test_delete_archives_by_default_and_the_document_can_be_restored(
    client: AsyncClient, owner: Actor, blob_root: Path
) -> None:
    document = await upload(client, owner, primary="true")
    document_id = document["id"]

    response = await client.delete(f"/v1/documents/{document_id}", headers=owner.headers)
    assert response.status_code == 204

    listing = await client.get("/v1/documents", headers=owner.headers)
    assert listing.json()["items"] == []
    with_archived = await client.get(
        "/v1/documents", headers=owner.headers, params={"include_archived": "true"}
    )
    archived = with_archived.json()["items"][0]
    assert archived["id"] == document_id
    assert archived["archived_at"] is not None
    assert archived["is_primary"] is False  # an archived document is never the primary

    # Content is untouched and still reachable by ID.
    assert len(stored_files(blob_root)) == 1
    text = await client.get(f"/v1/documents/{document_id}/text", headers=owner.headers)
    assert text.json()["text"] == RESUME_TEXT

    # Archived documents cannot be promoted or extended until restored.
    promote = await client.patch(
        f"/v1/documents/{document_id}", headers=owner.headers, json={"is_primary": True}
    )
    assert promote.status_code == 409
    assert promote.json()["code"] == "document_archived"

    restored = await client.patch(
        f"/v1/documents/{document_id}", headers=owner.headers, json={"archived": False}
    )
    assert restored.json()["archived_at"] is None
    listing = await client.get("/v1/documents", headers=owner.headers)
    assert [item["id"] for item in listing.json()["items"]] == [document_id]


async def test_permanent_delete_removes_rows_and_files(
    client: AsyncClient, owner: Actor, blob_root: Path
) -> None:
    document = await upload(client, owner, content=make_pdf("one"))
    await client.post(
        f"/v1/documents/{document['id']}/versions",
        headers=owner.headers,
        files={"file": ("v2.pdf", make_pdf("two"), PDF_TYPE)},
    )
    keeper = await upload(client, owner, title="Keeper", content=make_pdf("keep"))
    assert len(stored_files(blob_root)) == 3

    response = await client.delete(
        f"/v1/documents/{document['id']}", headers=owner.headers, params={"permanent": "true"}
    )

    assert response.status_code == 204
    gone = await client.get(f"/v1/documents/{document['id']}", headers=owner.headers)
    assert gone.status_code == 404
    assert len(stored_files(blob_root)) == 1
    kept = await client.get(f"/v1/documents/{keeper['id']}/download", headers=owner.headers)
    assert kept.status_code == 200


# --- authorization --------------------------------------------------------------


async def test_read_only_key_can_read_but_not_change_documents(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory, blob_root: Path
) -> None:
    document = await upload(client, owner)
    reader = await make_actor([Scope.READ], user=owner.user)
    document_id = document["id"]

    assert (await client.get("/v1/documents", headers=reader.headers)).status_code == 200
    assert (
        await client.get(f"/v1/documents/{document_id}/text", headers=reader.headers)
    ).status_code == 200
    assert (
        await client.get(f"/v1/documents/{document_id}/download", headers=reader.headers)
    ).status_code == 200

    create = await client.post(
        "/v1/documents",
        headers=reader.headers,
        files={"file": ("x.pdf", make_pdf("x"), PDF_TYPE)},
        data={"kind": "resume"},
    )
    patch = await client.patch(
        f"/v1/documents/{document_id}", headers=reader.headers, json={"title": "Hacked"}
    )
    delete = await client.delete(f"/v1/documents/{document_id}", headers=reader.headers)
    new_version = await client.post(
        f"/v1/documents/{document_id}/versions",
        headers=reader.headers,
        files={"file": ("x.pdf", make_pdf("x"), PDF_TYPE)},
    )

    for response in (create, patch, delete, new_version):
        assert response.status_code == 403
        assert response.json()["required_scopes"] == ["write"]
    assert len(stored_files(blob_root)) == 1  # the refused uploads left no files


async def test_write_only_key_cannot_read_documents(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    document = await upload(client, owner)
    writer = await make_actor([Scope.WRITE], user=owner.user)

    response = await client.get(f"/v1/documents/{document['id']}/text", headers=writer.headers)

    assert response.status_code == 403
    assert response.json()["required_scopes"] == ["read"]


async def test_documents_are_invisible_to_other_users(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    document = await upload(client, owner, primary="true")
    other = await make_actor()
    document_id = document["id"]

    listing = await client.get("/v1/documents", headers=other.headers)
    assert listing.json()["items"] == []

    attempts = [
        await client.get(f"/v1/documents/{document_id}", headers=other.headers),
        await client.get(f"/v1/documents/{document_id}/text", headers=other.headers),
        await client.get(f"/v1/documents/{document_id}/download", headers=other.headers),
        await client.get(f"/v1/documents/{document_id}/versions", headers=other.headers),
        await client.patch(
            f"/v1/documents/{document_id}", headers=other.headers, json={"title": "Mine now"}
        ),
        await client.delete(
            f"/v1/documents/{document_id}", headers=other.headers, params={"permanent": "true"}
        ),
        await client.post(
            f"/v1/documents/{document_id}/versions",
            headers=other.headers,
            files={"file": ("x.pdf", make_pdf("x"), PDF_TYPE)},
        ),
    ]
    # 404, not 403: the other user learns nothing about whether the ID exists.
    assert [response.status_code for response in attempts] == [404] * 7

    # The other user's own primary resume does not disturb the owner's.
    await upload(client, other, primary="true", content=make_pdf("theirs"))
    mine = await client.get(f"/v1/documents/{document_id}", headers=owner.headers)
    assert mine.json()["is_primary"] is True
    assert mine.json()["title"] == "resume"


async def test_malformed_document_id_is_a_validation_error(
    client: AsyncClient, owner: Actor
) -> None:
    response = await client.get("/v1/documents/not-a-uuid", headers=owner.headers)

    assert response.status_code == 422


async def test_unknown_document_is_not_found(client: AsyncClient, owner: Actor) -> None:
    response = await client.get(f"/v1/documents/{uuid.uuid4()}", headers=owner.headers)

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


# --- retries and audit ----------------------------------------------------------


async def test_upload_retried_with_the_same_idempotency_key_creates_one_document(
    client: AsyncClient, owner: Actor, blob_root: Path
) -> None:
    pdf = make_pdf(RESUME_TEXT)
    headers = {"Idempotency-Key": "upload-resume-1"}

    first = await upload(client, owner, content=pdf, headers=headers)
    retry = await client.post(
        "/v1/documents",
        headers={**owner.headers, **headers},
        files={"file": ("resume.pdf", pdf, PDF_TYPE)},
        data={"kind": "resume"},
    )

    assert retry.status_code == 201
    assert retry.headers["idempotent-replayed"] == "true"
    assert retry.json() == first
    listing = await client.get("/v1/documents", headers=owner.headers)
    assert len(listing.json()["items"]) == 1
    assert len(stored_files(blob_root)) == 1

    different = await client.post(
        "/v1/documents",
        headers={**owner.headers, **headers},
        files={"file": ("resume.pdf", make_pdf("something else"), PDF_TYPE)},
        data={"kind": "resume"},
    )
    assert different.status_code == 422
    assert different.json()["code"] == "idempotency_key_reused"


async def test_content_access_and_changes_are_audited(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    document = await upload(client, owner)
    agent = await make_actor([Scope.READ], user=owner.user)
    await client.get(f"/v1/documents/{document['id']}/text", headers=agent.headers)
    await client.get(f"/v1/documents/{document['id']}/download", headers=agent.headers)
    await client.get("/v1/documents", headers=agent.headers)  # metadata listing: not audited

    events = (
        await client.get(
            "/v1/audit-events", headers=owner.headers, params={"resource_type": "document"}
        )
    ).json()["items"]

    assert [(event["action"], event["api_key_id"]) for event in events] == [
        ("document.download", str(agent.api_key.id)),
        ("document.read_text", str(agent.api_key.id)),
        ("document.create", str(owner.api_key.id)),
    ]
    assert all(event["resource_id"] == document["id"] for event in events)


async def test_oversized_upload_is_rejected_and_nothing_is_stored(
    client: AsyncClient, owner: Actor, blob_root: Path
) -> None:
    from jobkb.config import Settings

    limit = Settings(_env_file=None).max_upload_bytes

    response = await client.post(
        "/v1/documents",
        headers=owner.headers,
        files={"file": ("big.bin", b"\x00" * (limit + 2 * 1024 * 1024), "application/pdf")},
        data={"kind": "resume"},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"

    # Just over the limit: small enough to pass the whole-request check, so this is
    # caught when the file itself is measured.
    barely = await client.post(
        "/v1/documents",
        headers=owner.headers,
        files={"file": ("big.bin", b"\x00" * (limit + 1), "application/pdf")},
        data={"kind": "resume"},
    )
    assert barely.status_code == 413
    assert barely.json()["max_bytes"] == limit
    assert stored_files(blob_root) == []
