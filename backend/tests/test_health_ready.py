from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.database.session import DatabaseReadiness
from app.main import create_app


async def test_health_endpoint_returns_ok(api_client: AsyncClient) -> None:
    res = await api_client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "CampusOS API"
    assert body["environment"] == "test"
    assert "X-Correlation-ID" in res.headers


async def test_readiness_reports_not_configured_when_db_unset(api_client: AsyncClient) -> None:
    res = await api_client.get("/api/v1/ready")
    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "not_configured"


async def test_readiness_reports_ready_when_db_healthy() -> None:
    app = create_app(Settings(APP_ENV="test"))

    async def fake_ready() -> DatabaseReadiness:
        return DatabaseReadiness(status="ready", detail="PostgreSQL connection verified.")

    async with app.router.lifespan_context(app):
        app.state.db_manager.check_readiness = fake_ready  # type: ignore[method-assign]
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            res = await client.get("/api/v1/ready")
            assert res.status_code == 200
            assert res.json()["status"] == "ready"


async def test_readiness_sanitizes_db_failures_without_leaking_secrets() -> None:
    secret_dsn = "postgresql+asyncpg://campusos_app:UltraSecretPass99@db.internal:5432/campusos"
    app = create_app(Settings(APP_ENV="development", DATABASE_URL=secret_dsn))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        res = await client.get("/api/v1/ready")
        assert res.status_code == 503
        raw_text = res.text
        assert "UltraSecretPass99" not in raw_text
        assert "db.internal" not in raw_text
        assert res.json()["checks"]["database"]["status"] == "unavailable"


async def test_cors_allows_configured_origin_and_blocks_unknown_origin(
    api_client: AsyncClient,
) -> None:
    ok_res = await api_client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok_res.headers.get("access-control-allow-origin") == "http://localhost:3000"

    blocked_res = await api_client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert blocked_res.headers.get("access-control-allow-origin") is None
