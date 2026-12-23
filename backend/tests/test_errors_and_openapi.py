from fastapi import Query
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.errors import CampusOSError
from app.main import create_app


async def test_openapi_schema_and_docs_available(api_client: AsyncClient) -> None:
    schema_res = await api_client.get("/api/v1/openapi.json")
    assert schema_res.status_code == 200
    openapi = schema_res.json()
    assert openapi["info"]["title"] == "CampusOS API"
    assert "/api/v1/health" in openapi["paths"]
    assert "/api/v1/ready" in openapi["paths"]


async def test_structured_rfc9457_errors_for_validation_and_domain_errors() -> None:
    app = create_app(Settings(APP_ENV="test"))

    @app.get("/api/v1/_test-domain-error")
    async def trigger_domain_error() -> None:
        raise CampusOSError(
            status_code=409,
            code="TEST_CONFLICT",
            title="Conflict",
            detail="Sample conflict",
        )

    @app.get("/api/v1/_test-validation")
    async def trigger_validation(limit: int = Query(ge=1)) -> dict[str, int]:
        return {"limit": limit}

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        dom_res = await client.get("/api/v1/_test-domain-error")
        assert dom_res.status_code == 409
        dom_body = dom_res.json()
        assert dom_body["code"] == "TEST_CONFLICT"
        assert dom_body["correlation_id"].startswith("req_")

        val_res = await client.get("/api/v1/_test-validation?limit=0")
        assert val_res.status_code == 422
        val_body = val_res.json()
        assert val_body["code"] == "VALIDATION_ERROR"
        assert len(val_body["errors"]) == 1
