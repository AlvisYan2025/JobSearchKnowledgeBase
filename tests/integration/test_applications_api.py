import uuid
from typing import Any

import pytest
from httpx import AsyncClient

from jobkb.core.security import Scope
from tests.integration.conftest import Actor, ActorFactory
from tests.support.files import PDF_TYPE, make_pdf


async def record(client: AsyncClient, actor: Actor, **fields: Any) -> dict[str, Any]:
    payload = {"company": "Acme Corp", "role_title": "Backend Engineer", **fields}
    response = await client.post("/v1/applications", headers=actor.headers, json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def add_event(
    client: AsyncClient, actor: Actor, application_id: str, **fields: Any
) -> dict[str, Any]:
    response = await client.post(
        f"/v1/applications/{application_id}/events", headers=actor.headers, json=fields
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def upload_resume(
    client: AsyncClient, actor: Actor, text: str = "Jane Doe, engineer"
) -> dict[str, Any]:
    response = await client.post(
        "/v1/documents",
        headers=actor.headers,
        files={"file": ("resume.pdf", make_pdf(text), PDF_TYPE)},
        data={"kind": "resume", "title": "Resume"},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def add_version(client: AsyncClient, actor: Actor, document_id: str, text: str) -> None:
    response = await client.post(
        f"/v1/documents/{document_id}/versions",
        headers=actor.headers,
        files={"file": ("resume-v2.pdf", make_pdf(text), PDF_TYPE)},
    )
    assert response.status_code == 201, response.text


# --- recording ------------------------------------------------------------------


async def test_recording_an_application_starts_its_timeline(
    client: AsyncClient, owner: Actor
) -> None:
    body = await record(
        client,
        owner,
        location="Berlin",
        work_mode="hybrid",
        employment_type="full_time",
        posting_url="https://jobs.example.com/acme/123",
        source="linkedin",
        external_id="REQ-123",
        job_description="We are looking for a backend engineer who knows Postgres.",
        notes="Referred by Sam",
        extra={"salary_range": {"min": 90000, "max": 110000, "currency": "EUR"}},
    )

    assert body["company"] == "Acme Corp"
    assert body["role_title"] == "Backend Engineer"
    assert body["status"] == "applied"
    assert body["applied_at"] is not None
    assert body["status_changed_at"] == body["applied_at"]
    assert body["work_mode"] == "hybrid"
    assert body["job_description"].startswith("We are looking")
    assert body["extra"]["salary_range"]["max"] == 110000
    assert body["documents"] == []
    assert [(e["type"], e["from_status"], e["to_status"]) for e in body["events"]] == [
        ("status_change", None, "applied")
    ]

    fetched = await client.get(f"/v1/applications/{body['id']}", headers=owner.headers)
    assert fetched.status_code == 200
    assert fetched.json() == body


async def test_a_saved_posting_has_no_applied_date_until_it_is_applied_to(
    client: AsyncClient, owner: Actor
) -> None:
    saved = await record(client, owner, status="saved")
    assert saved["applied_at"] is None

    applied = await add_event(
        client,
        owner,
        saved["id"],
        type="status_change",
        status="applied",
        occurred_at="2026-11-02T09:30:00Z",
    )

    assert applied["status"] == "applied"
    assert applied["applied_at"] == "2026-11-02T09:30:00Z"
    assert applied["status_changed_at"] == "2026-11-02T09:30:00Z"


async def test_a_backdated_application_keeps_the_given_date(
    client: AsyncClient, owner: Actor
) -> None:
    # A plain date and a timestamp without a zone are both read as UTC.
    by_date = await record(client, owner, applied_at="2026-10-01")
    by_naive_time = await record(client, owner, company="Globex", applied_at="2026-10-02T14:00:00")

    assert by_date["applied_at"] == "2026-10-01T00:00:00Z"
    assert by_naive_time["applied_at"] == "2026-10-02T14:00:00Z"
    assert by_date["events"][0]["occurred_at"] == "2026-10-01T00:00:00Z"


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"role_title": "Engineer"}, "body.company"),
        ({"company": "   ", "role_title": "Engineer"}, "body.company"),
        ({"company": "Acme", "role_title": "Engineer", "status": "ghosted"}, "body.status"),
        ({"company": "Acme", "role_title": "Engineer", "work_mode": "moon"}, "body.work_mode"),
        (
            {"company": "Acme", "role_title": "Engineer", "posting_url": "javascript:alert(1)"},
            "body.posting_url",
        ),
        ({"company": "Acme", "role_title": "Engineer", "salary": 5}, "body.salary"),
        (
            {"company": "Acme", "role_title": "Engineer", "extra": {"blob": "x" * 20_000}},
            "body.extra",
        ),
    ],
)
async def test_invalid_applications_are_rejected(
    client: AsyncClient, owner: Actor, payload: dict[str, Any], field: str
) -> None:
    response = await client.post("/v1/applications", headers=owner.headers, json=payload)

    assert response.status_code == 422, response.text
    assert field in [error["field"] for error in response.json()["errors"]]
    listing = await client.get("/v1/applications", headers=owner.headers)
    assert listing.json()["items"] == []


# --- duplicates and retries -----------------------------------------------------


async def test_a_second_open_application_for_the_same_role_is_reported(
    client: AsyncClient, owner: Actor
) -> None:
    first = await record(client, owner)

    response = await client.post(
        "/v1/applications",
        headers=owner.headers,
        json={"company": "ACME corp", "role_title": "backend engineer"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "duplicate_application"
    assert response.json()["existing_application_id"] == first["id"]

    # A different role at the same company is not a duplicate.
    await record(client, owner, role_title="Data Engineer")
    # Nor is the same role once the first application is closed.
    await add_event(client, owner, first["id"], type="status_change", status="rejected")
    again = await record(client, owner)
    assert again["id"] != first["id"]


async def test_allow_duplicate_records_it_anyway(client: AsyncClient, owner: Actor) -> None:
    first = await record(client, owner)
    second = await record(client, owner, allow_duplicate=True)

    assert second["id"] != first["id"]


async def test_retry_with_the_same_idempotency_key_records_one_application(
    client: AsyncClient, owner: Actor
) -> None:
    headers = {**owner.headers, "Idempotency-Key": "apply-acme-backend"}
    payload = {"company": "Acme Corp", "role_title": "Backend Engineer"}

    first = await client.post("/v1/applications", headers=headers, json=payload)
    retry = await client.post("/v1/applications", headers=headers, json=payload)

    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json()
    assert retry.headers["Idempotent-Replayed"] == "true"
    listing = await client.get("/v1/applications", headers=owner.headers)
    assert len(listing.json()["items"]) == 1


# --- status changes -------------------------------------------------------------


async def test_status_changes_are_recorded_on_the_timeline(
    client: AsyncClient, owner: Actor
) -> None:
    application = await record(client, owner, applied_at="2026-11-01T10:00:00Z")
    application_id = application["id"]

    await add_event(
        client,
        owner,
        application_id,
        type="status_change",
        status="screening",
        occurred_at="2026-11-05T10:00:00Z",
        title="Recruiter reached out",
    )
    body = await add_event(
        client,
        owner,
        application_id,
        type="status_change",
        status="interview",
        occurred_at="2026-11-12T10:00:00Z",
    )

    assert body["status"] == "interview"
    assert body["status_changed_at"] == "2026-11-12T10:00:00Z"
    assert body["applied_at"] == "2026-11-01T10:00:00Z"  # unchanged
    assert [(e["from_status"], e["to_status"]) for e in body["events"]] == [
        ("screening", "interview"),
        ("applied", "screening"),
        (None, "applied"),
    ]
    assert body["events"][1]["title"] == "Recruiter reached out"

    events = await client.get(f"/v1/applications/{application_id}/events", headers=owner.headers)
    assert events.status_code == 200
    assert events.json() == body["events"]


async def test_other_events_are_added_without_changing_the_status(
    client: AsyncClient, owner: Actor
) -> None:
    application = await record(client, owner)

    body = await add_event(
        client,
        owner,
        application["id"],
        type="interview",
        title="Technical phone screen",
        body="45 minutes, system design",
        occurred_at="2026-12-15T15:00:00Z",
        data={"interviewers": ["Sam Lee"], "link": "https://meet.example.com/abc"},
    )

    assert body["status"] == "applied"
    assert body["status_changed_at"] == application["status_changed_at"]
    assert body["updated_at"] > application["updated_at"]
    event = next(e for e in body["events"] if e["type"] == "interview")
    assert event["title"] == "Technical phone screen"
    assert event["from_status"] is None
    assert event["to_status"] is None
    assert event["data"]["interviewers"] == ["Sam Lee"]


async def test_a_closed_application_only_changes_status_when_reopened(
    client: AsyncClient, owner: Actor
) -> None:
    application = await record(client, owner)
    application_id = application["id"]
    await add_event(client, owner, application_id, type="status_change", status="rejected")

    refused = await client.post(
        f"/v1/applications/{application_id}/events",
        headers=owner.headers,
        json={"type": "status_change", "status": "interview"},
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "application_closed"

    # Notes can still be added to a closed application.
    await add_event(client, owner, application_id, type="note", body="Asked for feedback")

    reopened = await add_event(
        client, owner, application_id, type="status_change", status="interview", reopen=True
    )
    assert reopened["status"] == "interview"
    assert len(reopened["events"]) == 4


async def test_changing_to_the_current_status_is_refused(client: AsyncClient, owner: Actor) -> None:
    application = await record(client, owner)

    response = await client.post(
        f"/v1/applications/{application['id']}/events",
        headers=owner.headers,
        json={"type": "status_change", "status": "applied"},
    )

    assert response.status_code == 409
    assert response.json()["code"] == "status_unchanged"


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "status_change"},  # no status
        {"type": "note", "status": "offer", "body": "x"},  # status on a non-status event
        {"type": "note"},  # nothing to say
        {"type": "party", "body": "x"},
        {"type": "status_change", "status": "promoted"},
    ],
)
async def test_invalid_events_are_rejected(
    client: AsyncClient, owner: Actor, payload: dict[str, Any]
) -> None:
    application = await record(client, owner)

    response = await client.post(
        f"/v1/applications/{application['id']}/events", headers=owner.headers, json=payload
    )

    assert response.status_code == 422, response.text
    fetched = await client.get(f"/v1/applications/{application['id']}", headers=owner.headers)
    assert len(fetched.json()["events"]) == 1
    assert fetched.json()["status"] == "applied"


async def test_event_retried_with_the_same_idempotency_key_is_added_once(
    client: AsyncClient, owner: Actor
) -> None:
    application = await record(client, owner)
    url = f"/v1/applications/{application['id']}/events"
    headers = {**owner.headers, "Idempotency-Key": "acme-screening"}
    payload = {"type": "status_change", "status": "screening"}

    first = await client.post(url, headers=headers, json=payload)
    retry = await client.post(url, headers=headers, json=payload)

    # Without the key the retry would be refused as 'status_unchanged'.
    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json()
    assert len(retry.json()["events"]) == 2


# --- updating and deleting ------------------------------------------------------


async def test_patch_changes_only_the_fields_sent_and_null_clears(
    client: AsyncClient, owner: Actor
) -> None:
    application = await record(
        client, owner, location="Berlin", notes="Keep me", source="linkedin", extra={"a": 1}
    )

    response = await client.patch(
        f"/v1/applications/{application['id']}",
        headers=owner.headers,
        json={"role_title": "Senior Backend Engineer", "location": None, "extra": {"b": 2}},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["role_title"] == "Senior Backend Engineer"
    assert body["location"] is None
    assert body["extra"] == {"b": 2}
    assert body["notes"] == "Keep me"
    assert body["source"] == "linkedin"
    assert body["company"] == "Acme Corp"
    assert body["updated_at"] > application["updated_at"]


async def test_status_cannot_be_patched(client: AsyncClient, owner: Actor) -> None:
    application = await record(client, owner)

    response = await client.patch(
        f"/v1/applications/{application['id']}", headers=owner.headers, json={"status": "offer"}
    )

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "body.status"


async def test_required_fields_cannot_be_cleared(client: AsyncClient, owner: Actor) -> None:
    application = await record(client, owner)

    response = await client.patch(
        f"/v1/applications/{application['id']}", headers=owner.headers, json={"company": None}
    )

    assert response.status_code == 422
    assert "'company' cannot be cleared" in response.json()["errors"][0]["message"]


async def test_delete_removes_the_application_and_its_timeline(
    client: AsyncClient, owner: Actor
) -> None:
    application = await record(client, owner)
    keeper = await record(client, owner, company="Globex")
    await add_event(client, owner, application["id"], type="note", body="hello")

    response = await client.delete(f"/v1/applications/{application['id']}", headers=owner.headers)

    assert response.status_code == 204
    gone = await client.get(f"/v1/applications/{application['id']}", headers=owner.headers)
    assert gone.status_code == 404
    listing = await client.get("/v1/applications", headers=owner.headers)
    assert [item["id"] for item in listing.json()["items"]] == [keeper["id"]]


# --- submitted documents --------------------------------------------------------


async def test_the_submitted_document_version_stays_pinned(
    client: AsyncClient, owner: Actor
) -> None:
    resume = await upload_resume(client, owner, "Resume as sent to Acme")
    application = await record(client, owner, documents=[{"document_id": resume["id"]}])

    linked = application["documents"]
    assert len(linked) == 1
    assert linked[0]["document_id"] == resume["id"]
    assert linked[0]["kind"] == "resume"
    assert linked[0]["version_number"] == 1
    assert linked[0]["is_latest_version"] is True

    # The resume is revised afterwards: the application still shows what was sent.
    await add_version(client, owner, resume["id"], "Resume revised later")
    fetched = (
        await client.get(f"/v1/applications/{application['id']}", headers=owner.headers)
    ).json()
    assert fetched["documents"][0]["version_number"] == 1
    assert fetched["documents"][0]["is_latest_version"] is False

    sent = await client.get(
        f"/v1/documents/{resume['id']}/text", headers=owner.headers, params={"version": 1}
    )
    assert "as sent to Acme" in sent.json()["text"]


async def test_documents_can_be_attached_replaced_and_detached(
    client: AsyncClient, owner: Actor
) -> None:
    resume = await upload_resume(client, owner, "first")
    await add_version(client, owner, resume["id"], "second")
    application = await record(client, owner)
    url = f"/v1/applications/{application['id']}/documents"

    attached = await client.put(
        url, headers=owner.headers, json={"document_id": resume["id"], "version_number": 1}
    )
    assert attached.status_code == 200, attached.text
    assert [d["version_number"] for d in attached.json()["documents"]] == [1]

    # Attaching the same document again replaces the pinned version.
    replaced = await client.put(url, headers=owner.headers, json={"document_id": resume["id"]})
    assert [d["version_number"] for d in replaced.json()["documents"]] == [2]

    detached = await client.delete(f"{url}/{resume['id']}", headers=owner.headers)
    assert detached.status_code == 204
    again = await client.delete(f"{url}/{resume['id']}", headers=owner.headers)
    assert again.status_code == 404
    fetched = await client.get(f"/v1/applications/{application['id']}", headers=owner.headers)
    assert fetched.json()["documents"] == []


async def test_unknown_documents_are_rejected_and_nothing_is_recorded(
    client: AsyncClient, owner: Actor
) -> None:
    resume = await upload_resume(client, owner)
    cases = [
        ([{"document_id": str(uuid.uuid4())}], "unknown_document"),
        ([{"document_id": resume["id"], "version_number": 9}], "unknown_document_version"),
        ([{"document_id": resume["id"]}, {"document_id": resume["id"]}], "duplicate_document"),
    ]

    for documents, code in cases:
        response = await client.post(
            "/v1/applications",
            headers=owner.headers,
            json={"company": "Acme", "role_title": "Engineer", "documents": documents},
        )
        assert response.status_code == 422, response.text
        assert response.json()["code"] == code

    listing = await client.get("/v1/applications", headers=owner.headers)
    assert listing.json()["items"] == []


async def test_a_submitted_document_cannot_be_deleted_permanently(
    client: AsyncClient, owner: Actor
) -> None:
    resume = await upload_resume(client, owner)
    application = await record(client, owner, documents=[{"document_id": resume["id"]}])

    refused = await client.delete(
        f"/v1/documents/{resume['id']}", headers=owner.headers, params={"permanent": "true"}
    )
    assert refused.status_code == 409
    assert refused.json()["code"] == "document_in_use"
    # The refusal changed nothing: the file is still downloadable.
    download = await client.get(f"/v1/documents/{resume['id']}/download", headers=owner.headers)
    assert download.status_code == 200

    # Archiving is still allowed, and the application keeps its link.
    archived = await client.delete(f"/v1/documents/{resume['id']}", headers=owner.headers)
    assert archived.status_code == 204
    fetched = await client.get(f"/v1/applications/{application['id']}", headers=owner.headers)
    assert len(fetched.json()["documents"]) == 1

    # Once the application is gone, so is the reason to keep the document.
    await client.delete(f"/v1/applications/{application['id']}", headers=owner.headers)
    deleted = await client.delete(
        f"/v1/documents/{resume['id']}", headers=owner.headers, params={"permanent": "true"}
    )
    assert deleted.status_code == 204


# --- listing and stats ----------------------------------------------------------


async def test_list_filters(client: AsyncClient, owner: Actor) -> None:
    acme = await record(client, owner, applied_at="2026-10-01", job_description="Kubernetes and Go")
    globex = await record(
        client, owner, company="Globex", role_title="Data Engineer", applied_at="2026-11-01"
    )
    initech = await record(
        client, owner, company="Initech 100%", role_title="Platform Engineer", status="saved"
    )
    await add_event(client, owner, globex["id"], type="status_change", status="rejected")

    async def ids(**params: Any) -> set[str]:
        response = await client.get("/v1/applications", headers=owner.headers, params=params)
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["items"]}

    assert await ids() == {acme["id"], globex["id"], initech["id"]}
    assert await ids(status="applied") == {acme["id"]}
    assert await ids(status=["applied", "saved"]) == {acme["id"], initech["id"]}
    assert await ids(open="true") == {acme["id"], initech["id"]}
    assert await ids(open="true", status="rejected") == set()
    assert await ids(company="glob") == {globex["id"]}
    assert await ids(q="kubernetes") == {acme["id"]}
    assert await ids(q="engineer") == {acme["id"], globex["id"], initech["id"]}
    # LIKE wildcards in the search text are taken literally.
    assert await ids(q="100%") == {initech["id"]}
    assert await ids(q="%") == {initech["id"]}
    assert await ids(applied_from="2026-10-15") == {globex["id"]}
    assert await ids(applied_to="2026-10-15") == {acme["id"]}
    assert await ids(applied_from="2026-09-01", applied_to="2026-12-01") == {
        acme["id"],
        globex["id"],
    }


async def test_list_omits_the_job_description_and_paginates_newest_first(
    client: AsyncClient, owner: Actor
) -> None:
    created = [
        (await record(client, owner, company=f"Company {i}", job_description="long text"))["id"]
        for i in range(5)
    ]

    first = (
        await client.get("/v1/applications", headers=owner.headers, params={"limit": 2})
    ).json()
    second = (
        await client.get(
            "/v1/applications",
            headers=owner.headers,
            params={"limit": 2, "cursor": first["next_cursor"]},
        )
    ).json()
    third = (
        await client.get(
            "/v1/applications",
            headers=owner.headers,
            params={"limit": 2, "cursor": second["next_cursor"]},
        )
    ).json()

    pages = [first, second, third]
    assert [item["id"] for page in pages for item in page["items"]] == created[::-1]
    assert third["next_cursor"] is None
    assert "job_description" not in first["items"][0]
    assert "events" not in first["items"][0]


async def test_stats_count_by_status(client: AsyncClient, owner: Actor) -> None:
    empty = (await client.get("/v1/applications/stats", headers=owner.headers)).json()
    assert empty["total"] == 0
    assert empty["open"] == 0
    assert set(empty["by_status"]) == {
        "saved",
        "applied",
        "screening",
        "interview",
        "offer",
        "accepted",
        "rejected",
        "withdrawn",
    }

    await record(client, owner, company="A")
    await record(client, owner, company="B")
    await record(client, owner, company="C", status="saved")
    rejected = await record(client, owner, company="D")
    await add_event(client, owner, rejected["id"], type="status_change", status="rejected")

    stats = (await client.get("/v1/applications/stats", headers=owner.headers)).json()
    assert stats["total"] == 4
    assert stats["open"] == 3
    assert stats["by_status"]["applied"] == 2
    assert stats["by_status"]["saved"] == 1
    assert stats["by_status"]["rejected"] == 1
    assert stats["by_status"]["offer"] == 0


# --- access ---------------------------------------------------------------------


async def test_read_only_key_can_read_but_not_change_applications(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    resume = await upload_resume(client, owner)
    application = await record(client, owner)
    reader = await make_actor([Scope.READ], user=owner.user)
    url = f"/v1/applications/{application['id']}"

    for path in ("/v1/applications", "/v1/applications/stats", url, f"{url}/events"):
        assert (await client.get(path, headers=reader.headers)).status_code == 200, path

    attempts = [
        await client.post(
            "/v1/applications", headers=reader.headers, json={"company": "X", "role_title": "Y"}
        ),
        await client.patch(url, headers=reader.headers, json={"notes": "changed"}),
        await client.post(
            f"{url}/events", headers=reader.headers, json={"type": "note", "body": "hi"}
        ),
        await client.put(
            f"{url}/documents", headers=reader.headers, json={"document_id": resume["id"]}
        ),
        await client.delete(url, headers=reader.headers),
    ]
    for response in attempts:
        assert response.status_code == 403, response.text
        assert response.json()["required_scopes"] == ["write"]

    unchanged = (await client.get(url, headers=owner.headers)).json()
    assert unchanged["notes"] is None
    assert len(unchanged["events"]) == 1
    assert unchanged["documents"] == []
    listing = await client.get("/v1/applications", headers=owner.headers)
    assert len(listing.json()["items"]) == 1


async def test_applications_are_invisible_to_other_users(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    resume = await upload_resume(client, owner)
    application = await record(client, owner, documents=[{"document_id": resume["id"]}])
    other = await make_actor()
    url = f"/v1/applications/{application['id']}"

    listing = await client.get("/v1/applications", headers=other.headers)
    assert listing.json()["items"] == []
    stats = await client.get("/v1/applications/stats", headers=other.headers)
    assert stats.json()["total"] == 0

    attempts = [
        await client.get(url, headers=other.headers),
        await client.get(f"{url}/events", headers=other.headers),
        await client.patch(url, headers=other.headers, json={"notes": "mine now"}),
        await client.post(
            f"{url}/events", headers=other.headers, json={"type": "note", "body": "hi"}
        ),
        await client.delete(f"{url}/documents/{resume['id']}", headers=other.headers),
        await client.delete(url, headers=other.headers),
    ]
    for response in attempts:
        assert response.status_code == 404, response.text

    # The other user is not told about a duplicate that is not theirs...
    theirs = await record(client, other)
    assert theirs["id"] != application["id"]
    # ...and cannot attach the owner's document to their own application.
    stolen = await client.put(
        f"/v1/applications/{theirs['id']}/documents",
        headers=other.headers,
        json={"document_id": resume["id"]},
    )
    assert stolen.status_code == 422
    assert stolen.json()["code"] == "unknown_document"

    intact = (await client.get(url, headers=owner.headers)).json()
    assert intact["notes"] is None
    assert len(intact["events"]) == 1
    assert len(intact["documents"]) == 1


async def test_unknown_and_malformed_ids(client: AsyncClient, owner: Actor) -> None:
    missing = await client.get(f"/v1/applications/{uuid.uuid4()}", headers=owner.headers)
    malformed = await client.get("/v1/applications/not-a-uuid", headers=owner.headers)

    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"
    assert malformed.status_code == 422


async def test_changes_are_audited(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    agent = await make_actor([Scope.READ, Scope.WRITE], user=owner.user)
    application = await record(client, agent)
    await add_event(client, agent, application["id"], type="status_change", status="offer")
    await client.patch(
        f"/v1/applications/{application['id']}", headers=agent.headers, json={"notes": "n"}
    )
    await client.delete(f"/v1/applications/{application['id']}", headers=agent.headers)

    events = (
        await client.get(
            "/v1/audit-events", headers=owner.headers, params={"resource_type": "application"}
        )
    ).json()["items"]

    actions = [event["action"] for event in events]
    assert actions == [
        "application.delete",
        "application.update",
        "application.add_event",
        "application.create",
    ]
    assert {event["api_key_id"] for event in events} == {str(agent.api_key.id)}
    assert {event["resource_id"] for event in events} == {application["id"]}
