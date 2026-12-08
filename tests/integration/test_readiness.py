from pathlib import Path

from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from jobkb.config import Settings
from jobkb.main import create_app


async def test_readyz_checks_the_real_database_and_blob_store(client: AsyncClient) -> None:
    response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok", "blob_store": "ok"}}


async def test_readyz_fails_when_the_database_is_unreachable(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        env="test",
        log_format="console",
        # Port 9 (discard) refuses connections immediately.
        database_url=SecretStr("postgresql+asyncpg://nobody:secret-pw@127.0.0.1:9/nothing"),
        blob_fs_root=str(tmp_path / "blobs"),
    )
    app = create_app(settings)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http,
    ):
        ready = await http.get("/readyz")
        live = await http.get("/healthz")

    assert ready.status_code == 503
    assert ready.json() == {
        "status": "unavailable",
        "checks": {"database": "failed", "blob_store": "ok"},
    }
    assert "secret-pw" not in ready.text
    # Liveness must not depend on the database, or an outage would restart every task.
    assert live.status_code == 200
