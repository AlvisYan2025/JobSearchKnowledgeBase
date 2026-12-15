"""Agent-written assessments and the per-user interview profile."""

import asyncio

from fastapi import FastAPI
from httpx import AsyncClient

from jobkb.core.security import Scope
from tests.integration.conftest import Actor, ActorFactory
from tests.integration.test_mcp import call, call_error, connect


async def _record(client: AsyncClient, actor: Actor) -> str:
    response = await client.post(
        "/v1/applications",
        headers=actor.headers,
        json={"company": "Acme Notes", "role_title": "Backend Engineer", "status": "saved"},
    )
    assert response.status_code == 201, response.text
    application_id: str = response.json()["id"]
    return application_id


async def test_assessment_updates_are_partial_and_audited(
    client: AsyncClient, owner: Actor
) -> None:
    application_id = await _record(client, owner)

    score = await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={"match_score": 82, "match_summary": "Strong backend match"},
    )
    assert score.status_code == 200, score.text
    assert score.json()["assessment"]["match_score"] == 82
    assert score.json()["assessment"]["hiring_steps"] == []

    steps = await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={
            "hiring_steps": [
                {"name": "Recruiter screen", "status": "scheduled", "notes": "Tuesday"}
            ],
            "preparation": [
                {
                    "title": "Review indexes",
                    "detail": "The posting mentions Postgres.",
                    "priority": "high",
                    "area": "system_design",
                }
            ],
        },
    )
    assert steps.status_code == 200, steps.text
    assessment = steps.json()["assessment"]
    assert assessment["match_score"] == 82
    assert assessment["match_summary"] == "Strong backend match"
    assert assessment["hiring_steps"] == [
        {"name": "Recruiter screen", "status": "scheduled", "notes": "Tuesday"}
    ]
    assert assessment["preparation"][0]["area"] == "system_design"

    cleared_score = await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={"match_score": None},
    )
    assert cleared_score.json()["assessment"]["match_score"] is None
    assert cleared_score.json()["assessment"]["hiring_steps"][0]["name"] == "Recruiter screen"

    listed = await client.get("/v1/applications", headers=owner.headers)
    assert "assessment" not in listed.json()["items"][0]

    removed = await client.delete(
        f"/v1/applications/{application_id}/assessment", headers=owner.headers
    )
    assert removed.status_code == 204
    fetched = await client.get(f"/v1/applications/{application_id}", headers=owner.headers)
    assert fetched.json()["assessment"] is None

    audit = await client.get(
        "/v1/audit-events",
        headers=owner.headers,
        params={"resource_type": "application", "resource_id": application_id},
    )
    actions = [event["action"] for event in audit.json()["items"]]
    assert "application.assessment.update" in actions
    assert "application.assessment.clear" in actions


async def test_assessment_rejects_a_bad_score_and_an_empty_save(
    client: AsyncClient, owner: Actor
) -> None:
    application_id = await _record(client, owner)

    too_high = await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={"match_score": 101},
    )
    assert too_high.status_code == 422
    assert too_high.json()["code"] == "validation_error"

    empty = await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={},
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "empty_update"


async def test_assessment_is_private_to_its_user(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    application_id = await _record(client, owner)
    await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={"match_summary": "Visible only to the owner"},
    )
    reader = await make_actor([Scope.READ], user=owner.user)
    other = await make_actor()

    forbidden = await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=reader.headers,
        json={"match_score": 10},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "insufficient_scope"

    hidden = await client.get(f"/v1/applications/{application_id}", headers=other.headers)
    assert hidden.status_code == 404
    assert hidden.json()["code"] == "not_found"
    context = await client.get("/v1/context", headers=other.headers)
    assert "Visible only to the owner" not in context.text


async def test_one_interview_area_does_not_wipe_another(
    client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    readiness = await client.put(
        "/v1/profile/interview",
        headers=owner.headers,
        json={"readiness": "developing", "readiness_summary": "Two areas to practice"},
    )
    assert readiness.status_code == 200, readiness.text

    first = await client.put(
        "/v1/profile/interview/areas/dsa",
        headers=owner.headers,
        json={
            "label": "Algorithms",
            "readiness": "developing",
            "strengths": "Graphs",
            "gaps": "Dynamic programming",
            "practice": [{"title": "Two pointers", "detail": "Daily"}],
            "position": 1,
        },
    )
    assert first.status_code == 200, first.text

    second = await client.put(
        "/v1/profile/interview/areas/system_design",
        headers=owner.headers,
        json={"label": "System design", "summary": "Draw the data flow", "position": 0},
    )
    assert second.status_code == 200, second.text
    areas = {area["key"]: area for area in second.json()["areas"]}
    assert list(areas) == ["system_design", "dsa"]
    assert areas["dsa"]["strengths"] == "Graphs"
    assert areas["dsa"]["practice"] == [{"title": "Two pointers", "detail": "Daily"}]
    assert second.json()["readiness"] == "developing"

    kept = await client.put(
        "/v1/profile/interview/areas/dsa",
        headers=owner.headers,
        json={"gaps": None},
    )
    assert kept.json()["areas"][1]["gaps"] is None
    assert kept.json()["areas"][1]["strengths"] == "Graphs"
    assert kept.json()["areas"][0]["key"] == "system_design"

    removed = await client.delete("/v1/profile/interview/areas/dsa", headers=owner.headers)
    assert removed.status_code == 204
    remaining = await client.get("/v1/profile/interview", headers=owner.headers)
    assert [area["key"] for area in remaining.json()["areas"]] == ["system_design"]

    bad_key = await client.put(
        "/v1/profile/interview/areas/Not A Key",
        headers=owner.headers,
        json={"label": "Nope"},
    )
    assert bad_key.status_code == 422
    assert bad_key.json()["code"] == "validation_error"

    other = await make_actor()
    theirs = await client.get("/v1/profile/interview", headers=other.headers)
    assert theirs.json()["areas"] == []
    assert theirs.json()["readiness"] is None


async def test_concurrent_first_profile_writes_are_serialized(
    client: AsyncClient, owner: Actor
) -> None:
    readiness_responses = await asyncio.gather(
        client.put(
            "/v1/profile/interview",
            headers=owner.headers,
            json={"readiness": "developing"},
        ),
        client.put(
            "/v1/profile/interview",
            headers=owner.headers,
            json={"readiness_summary": "Practice system design"},
        ),
    )
    assert all(response.status_code == 200 for response in readiness_responses), [
        response.text for response in readiness_responses
    ]

    area_responses = await asyncio.gather(
        client.put(
            "/v1/profile/interview/areas/system_design",
            headers=owner.headers,
            json={"label": "System design"},
        ),
        client.put(
            "/v1/profile/interview/areas/system_design",
            headers=owner.headers,
            json={"strengths": "Clear data flows"},
        ),
    )
    assert all(response.status_code == 200 for response in area_responses), [
        response.text for response in area_responses
    ]

    profile = await client.get("/v1/profile/interview", headers=owner.headers)
    assert profile.status_code == 200, profile.text
    assert profile.json()["readiness"] == "developing"
    assert profile.json()["readiness_summary"] == "Practice system design"
    assert profile.json()["areas"] == [
        {
            "key": "system_design",
            "label": "System design",
            "readiness": None,
            "summary": None,
            "strengths": "Clear data flows",
            "gaps": None,
            "practice": [],
            "position": 0,
            "additional": {},
        }
    ]


async def test_context_includes_the_profile_and_not_the_assessment(
    client: AsyncClient, owner: Actor
) -> None:
    application_id = await _record(client, owner)
    await client.put(
        f"/v1/applications/{application_id}/assessment",
        headers=owner.headers,
        json={"match_summary": "Phrase that must stay off the context payload"},
    )
    await client.put(
        "/v1/profile/interview/areas/dsa",
        headers=owner.headers,
        json={"label": "Algorithms", "summary": "Practice graphs"},
    )

    context = (await client.get("/v1/context", headers=owner.headers)).json()

    assert context["interview_profile"]["areas"][0]["key"] == "dsa"
    assert context["interview_profile"]["areas"][0]["summary"] == "Practice graphs"
    assert "Phrase that must stay off the context payload" not in str(context)
    assert "assessment" not in context["applications"]["recent"][0]


async def test_mcp_saves_an_assessment_and_an_area(
    app: FastAPI, client: AsyncClient, owner: Actor, make_actor: ActorFactory
) -> None:
    application_id = await _record(client, owner)
    reader = await make_actor([Scope.READ], user=owner.user)

    async with connect(app, owner) as mcp:
        saved = await call(
            mcp,
            "set_application_assessment",
            application_id=application_id,
            changes={"match_score": 70, "match_summary": "Worth a conversation"},
        )
        prepared = await call(
            mcp,
            "set_application_assessment",
            application_id=application_id,
            changes={"preparation": [{"title": "Read the blog", "priority": "low"}]},
        )
        profile = await call(
            mcp,
            "set_interview_area",
            key="DSA",
            changes={"label": "Algorithms", "strengths": "Graphs"},
        )
        readiness = await call(mcp, "set_interview_readiness", changes={"readiness": "ready"})
        fetched = await call(mcp, "get_application", application_id=application_id)
        again = await call(mcp, "get_interview_profile")
        bad_key = await call_error(mcp, "set_interview_area", key="Not a key", changes={})

    assert saved["assessment"]["match_score"] == 70
    assert prepared["assessment"]["match_score"] == 70
    assert prepared["assessment"]["preparation"][0]["title"] == "Read the blog"
    assert fetched["assessment"]["match_summary"] == "Worth a conversation"
    assert profile["areas"][0]["key"] == "dsa"
    assert readiness["readiness"] == "ready"
    assert again["areas"][0]["strengths"] == "Graphs"
    assert again["readiness"] == "ready"

    async with connect(app, reader) as mcp:
        refused = await call_error(
            mcp,
            "set_interview_area",
            key="execution",
            changes={"label": "Execution"},
        )
    assert "insufficient_scope" in refused
    assert "invalid_identifier" in bad_key
