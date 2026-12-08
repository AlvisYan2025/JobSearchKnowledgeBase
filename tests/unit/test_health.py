from fastapi import FastAPI
from httpx import AsyncClient

from jobkb import __version__


async def test_healthz_reports_version(client: AsyncClient) -> None:
    response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


async def test_readyz_is_ok_when_every_check_passes(app: FastAPI, client: AsyncClient) -> None:
    async def passing() -> None:
        return None

    app.state.readiness_checks = {"database": passing}

    response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok"}}


async def test_readyz_is_503_and_names_the_failing_check(app: FastAPI, client: AsyncClient) -> None:
    async def passing() -> None:
        return None

    async def failing() -> None:
        raise ConnectionError("connection refused: secret-host:5432")

    app.state.readiness_checks = {"database": passing, "blob_store": failing}

    response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"database": "ok", "blob_store": "failed"},
    }
    # The probe is unauthenticated, so failure details must not leak into it.
    assert "secret-host" not in response.text
