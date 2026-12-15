"""The read-only dashboard: sign in with an API key, then see only that user's records."""

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient

from jobkb.core.security import Scope
from tests.integration.conftest import Actor, ActorFactory

RESUME = b"Jane Doe\nSynthetic resume for the dashboard.\n"
SECRET = "000-00-0000"


async def _sign_in(client: AsyncClient, raw_key: str) -> None:
    response = await client.post("/app/login", data={"api_key": raw_key})
    assert response.status_code == 303, response.text
    assert response.headers["location"] == "/app"
    cookie = response.headers["set-cookie"]
    folded = cookie.lower()
    assert "jobkb_app=" in folded
    assert "httponly" in folded
    assert "samesite=lax" in folded
    assert "path=/app" in folded
    assert "secure" not in folded
    assert raw_key not in response.text


async def test_pages_require_a_session(client: AsyncClient) -> None:
    for path in ("/app", "/app/profile"):
        response = await client.get(path)

        assert response.status_code == 303
        assert response.headers["location"] == "/app/login"


async def test_login_rejects_a_bad_key_and_a_key_without_read(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    missing = await client.post("/app/login", data={"api_key": ""})
    assert missing.status_code == 422
    assert "Enter your API key" in missing.text
    assert "set-cookie" not in missing.headers

    wrong = await client.post("/app/login", data={"api_key": "jkb_000000000000_nope"})
    assert wrong.status_code == 401
    assert "not accepted" in wrong.text
    assert "set-cookie" not in wrong.headers

    writer = await make_actor(scopes=[Scope.WRITE])
    refused = await client.post("/app/login", data={"api_key": writer.raw_key})
    assert refused.status_code == 403
    assert "read scope" in refused.text
    assert "set-cookie" not in refused.headers
    assert writer.raw_key not in refused.text


async def test_home_shows_only_the_signed_in_users_records(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    owner = await make_actor()
    other = await make_actor()
    await _upload(client, owner, title="Owners resume")
    await _upload(client, other, title="Other persons resume")
    await client.post(
        "/v1/applications",
        headers=owner.headers,
        json={"company": "Acme Dashboard", "role_title": "Backend Engineer", "status": "saved"},
    )
    await client.post(
        "/v1/applications",
        headers=other.headers,
        json={"company": "Other Dashboard", "role_title": "Backend Engineer", "status": "saved"},
    )

    await _sign_in(client, owner.raw_key)
    home = await client.get("/app")

    assert home.status_code == 200
    assert owner.user.display_name in home.text
    assert "Owners resume" in home.text
    assert "Acme Dashboard" in home.text
    assert "Other persons resume" not in home.text
    assert "Other Dashboard" not in home.text
    assert owner.raw_key not in home.text

    # The cookie is not a credential for the API.
    api = await client.get("/v1/me")
    assert api.status_code == 401


async def test_home_lists_what_is_coming_up_on_open_applications(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    owner = await make_actor()
    other = await make_actor()
    soon = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    later = (datetime.now(UTC) + timedelta(days=20)).isoformat()
    past = (datetime.now(UTC) - timedelta(days=2)).isoformat()

    open_app = await client.post(
        "/v1/applications",
        headers=owner.headers,
        json={"company": "Soon Corp", "role_title": "Backend Engineer", "status": "interview"},
    )
    assert open_app.status_code == 201, open_app.text
    open_id = open_app.json()["id"]
    saved = await client.put(
        f"/v1/applications/{open_id}/assessment",
        headers=owner.headers,
        json={
            "hiring_steps": [
                {"name": "Phone screen", "status": "done"},
                {"name": "Recruiter screen", "status": "upcoming"},
                {"name": "Onsite", "status": "scheduled"},
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    for title, when in (
        ("Send thank-you", soon),
        ("Check in much later", later),
        ("Already sent", past),
    ):
        event = await client.post(
            f"/v1/applications/{open_id}/events",
            headers=owner.headers,
            json={"type": "follow_up", "title": title, "occurred_at": when},
        )
        assert event.status_code == 201, event.text

    closed = await client.post(
        "/v1/applications",
        headers=owner.headers,
        json={"company": "Closed Corp", "role_title": "Backend Engineer", "status": "rejected"},
    )
    assert closed.status_code == 201, closed.text
    closed_id = closed.json()["id"]
    await client.put(
        f"/v1/applications/{closed_id}/assessment",
        headers=owner.headers,
        json={"hiring_steps": [{"name": "Offer call", "status": "scheduled"}]},
    )
    await client.post(
        f"/v1/applications/{closed_id}/events",
        headers=owner.headers,
        json={"type": "follow_up", "title": "Closed follow up", "occurred_at": soon},
    )
    hidden = await client.post(
        "/v1/applications",
        headers=other.headers,
        json={"company": "Hidden Corp", "role_title": "Backend Engineer", "status": "interview"},
    )
    await client.put(
        f"/v1/applications/{hidden.json()['id']}/assessment",
        headers=other.headers,
        json={"hiring_steps": [{"name": "Hidden step", "status": "scheduled"}]},
    )

    await _sign_in(client, owner.raw_key)
    home = await client.get("/app")

    assert home.status_code == 200
    text = home.text
    assert text.index("Send thank-you") < text.index("Onsite") < text.index("Recruiter screen")
    assert "Soon Corp" in text
    for absent in (
        "Phone screen",
        "Check in much later",
        "Already sent",
        "Offer call",
        "Closed follow up",
        "Hidden step",
        "Hidden Corp",
    ):
        assert absent not in text


async def test_sensitive_facts_stay_redacted_without_the_scope(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    owner = await make_actor()
    reader = await make_actor(scopes=[Scope.READ], user=owner.user)
    saved = await client.put(
        "/v1/facts/identity/ssn",
        headers=owner.headers,
        json={"value": SECRET, "sensitive": True},
    )
    assert saved.status_code == 201, saved.text
    marked = await client.put(
        "/v1/facts/identity/note",
        headers=owner.headers,
        json={"value": "<script>alert(1)</script>"},
    )
    assert marked.status_code == 201, marked.text

    await _sign_in(client, reader.raw_key)
    page = await client.get("/app/facts")

    assert page.status_code == 200
    assert "Hidden. This key does not have the sensitive scope." in page.text
    assert SECRET not in page.text
    assert "<script>" not in page.text
    assert "alert(1)" in page.text


async def test_document_page_shows_text_and_download_is_audited(
    client: AsyncClient, owner: Actor
) -> None:
    created = await _upload(client, owner, title="Dashboard resume")
    document_id = created["id"]

    await _sign_in(client, owner.raw_key)
    page = await client.get(f"/app/documents/{document_id}")
    assert page.status_code == 200
    assert "Dashboard resume" in page.text
    assert "Jane Doe" in page.text

    download = await client.get(f"/app/documents/{document_id}/file")
    assert download.status_code == 200
    assert download.content == RESUME
    assert "attachment" in download.headers["content-disposition"]

    audit = await client.get(
        "/v1/audit-events", headers=owner.headers, params={"action": "document.download"}
    )
    assert audit.status_code == 200
    assert audit.json()["items"]

    missing = await client.get("/app/documents/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
    assert "not in this knowledge base" in missing.text


async def test_application_page_lists_the_submitted_document(
    client: AsyncClient, owner: Actor
) -> None:
    created = await _upload(client, owner, title="Submitted resume")
    recorded = await client.post(
        "/v1/applications",
        headers=owner.headers,
        json={
            "company": "Globex Dashboard",
            "role_title": "Platform Engineer",
            "status": "applied",
            "documents": [{"document_id": created["id"]}],
        },
    )
    assert recorded.status_code == 201, recorded.text

    await _sign_in(client, owner.raw_key)
    listing = await client.get("/app/applications")
    assert listing.status_code == 200
    assert "Globex Dashboard" in listing.text

    detail = await client.get(f"/app/applications/{recorded.json()['id']}")
    assert detail.status_code == 200
    assert "Submitted resume" in detail.text
    assert "Platform Engineer" in detail.text


async def test_logout_and_revocation_end_the_session(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    owner = await make_actor()
    await _sign_in(client, owner.raw_key)

    logged_out = await client.post("/app/logout")
    assert logged_out.status_code == 303
    assert logged_out.headers["location"] == "/app/login"
    assert "max-age=0" in logged_out.headers["set-cookie"].lower()
    assert (await client.get("/app")).status_code == 303

    await _sign_in(client, owner.raw_key)
    revoked = await client.delete(f"/v1/api-keys/{owner.api_key.id}", headers=owner.headers)
    assert revoked.status_code == 204
    again = await client.get("/app")
    assert again.status_code == 303
    assert again.headers["location"] == "/app/login"


async def test_dashboard_shows_the_assessment_and_interview_profile(
    client: AsyncClient, make_actor: ActorFactory
) -> None:
    owner = await make_actor()
    other = await make_actor()
    recorded = await client.post(
        "/v1/applications",
        headers=owner.headers,
        json={"company": "Initech", "role_title": "Backend Engineer", "status": "interview"},
    )
    assert recorded.status_code == 201, recorded.text
    application_id = recorded.json()["id"]
    assessment = await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={
            "match_score": 82,
            "match_summary": "Strong match",
            "hiring_steps": [{"name": "Onsite", "status": "upcoming"}],
            "preparation": [
                {"title": "Design a feed", "priority": "high", "area": "system_design"}
            ],
        },
    )
    assert assessment.status_code == 200, assessment.text
    await client.put(
        "/v1/profile/interview",
        headers=owner.headers,
        json={"readiness": "developing", "readiness_summary": "Close"},
    )
    await client.put(
        "/v1/profile/interview/areas/system_design",
        headers=owner.headers,
        json={"label": "System design", "position": 0, "strengths": "Draws the data flow"},
    )
    await client.put(
        "/v1/profile/interview/areas/dsa",
        headers=owner.headers,
        json={
            "label": "Algorithms",
            "position": 1,
            "gaps": "<script>alert(1)</script>",
            "practice": [{"title": "Two pointers"}],
        },
    )
    await client.put(
        "/v1/profile/interview/areas/product_sense",
        headers=other.headers,
        json={"label": "Other persons area"},
    )

    await _sign_in(client, owner.raw_key)
    home = await client.get("/app")
    assert home.status_code == 200
    assert "Interview profile" in home.text
    assert "developing" in home.text

    profile = await client.get("/app/profile")
    assert profile.status_code == 200
    assert profile.text.index("System design") < profile.text.index("Algorithms")
    assert "Draws the data flow" in profile.text
    assert "Two pointers" in profile.text
    assert "&lt;script&gt;" in profile.text
    assert "<script>" not in profile.text
    assert "Other persons area" not in profile.text
    assert "No practice areas yet" not in profile.text

    page = await client.get(f"/app/applications/{application_id}")
    assert page.status_code == 200
    assert "82 · Strong match" in page.text
    assert "Onsite" in page.text
    assert "Design a feed" in page.text
    assert "system design" in page.text


async def test_stylesheet_is_served(client: AsyncClient) -> None:
    response = await client.get("/app/static/app.css")
    assert response.status_code == 200
    assert "--ink" in response.text


async def _upload(client: AsyncClient, actor: Actor, *, title: str) -> dict[str, object]:
    response = await client.post(
        "/v1/documents",
        headers=actor.headers,
        files={"file": ("resume.txt", RESUME, "text/plain")},
        data={"kind": "resume", "title": title, "primary": "true"},
    )
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body
