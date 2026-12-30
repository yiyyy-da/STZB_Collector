"""基础接口与错误契约回归，不依赖 MuMu、网卡或 MySQL。"""

from datetime import datetime

import pytest
from fastapi import FastAPI, Query
from httpx import AsyncClient

from stzb.core.errors import AppError


async def test_health_and_openapi(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.headers["x-request-id"]
    assert (await client.get("/docs")).status_code == 200
    schema = (await client.get("/openapi.json")).json()
    assert "/api/status" in schema["paths"]
    assert "/api/seasons" in schema["paths"]
    assert "/api/seasons/{season_id}/select" in schema["paths"]
    assert "/api/battles" in schema["paths"]
    assert "/api/player-teams" in schema["paths"]
    assert "/api/lineup-stats" in schema["paths"]


async def test_status_does_not_claim_collection_or_database_is_ready(client: AsyncClient) -> None:
    response = await client.get("/api/status")
    assert response.status_code == 200
    data = response.json()
    assert data["service"]["status"] == "degraded"
    assert data["service"]["phase"] == "backend_api"
    assert data["service"]["server_time"].endswith("Z")
    assert datetime.fromisoformat(data["service"]["server_time"]).utcoffset().total_seconds() == 0
    assert data["season"] is None
    assert data["season_status"] == "unavailable"
    assert data["capture"]["status"] == "stopped"
    assert data["capture"]["session_id"] is None
    assert data["capture"]["dropped_packet_count"] is None
    assert data["parser"]["version"] is None
    assert data["dependencies"]["database"]["status"] == "not_configured"
    assert data["dependencies"]["tshark"]["status"] == "unavailable"


async def test_unknown_resource_uses_error_contract(client: AsyncClient) -> None:
    response = await client.get("/api/does-not-exist")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["x-request-id"]


async def test_validation_does_not_echo_sensitive_input(app: FastAPI, client: AsyncClient) -> None:
    @app.get("/test/validation")
    def validation(count: int = Query(ge=1)) -> dict[str, int]:
        return {"count": count}

    secret = "private-token-never-echo"
    response = await client.get("/test/validation", params={"count": secret})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"
    assert secret not in response.text
    assert "issues" in response.json()["error"]["details"]


async def test_application_error_keeps_status_and_request_id(
    app: FastAPI, client: AsyncClient
) -> None:
    @app.get("/test/domain-error")
    def fail() -> None:
        raise AppError("season_state_conflict", "当前赛季状态冲突", status_code=409)

    response = await client.get("/test/domain-error")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "season_state_conflict"
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


async def test_unexpected_error_is_sanitized(
    app: FastAPI, client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    @app.get("/test/unexpected")
    def fail() -> None:
        raise RuntimeError("mysql+pymysql://user:secret@localhost/private")

    with caplog.at_level("ERROR", logger="stzb.core.middleware"):
        response = await client.get("/test/unexpected")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]
    assert "secret" not in response.text
    assert "RuntimeError" not in response.text
    assert "secret" not in caplog.text
    assert "RuntimeError" in caplog.text


async def test_access_log_does_not_include_query_or_body(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level("INFO", logger="stzb.core.middleware"):
        response = await client.get("/health?token=private-query")
    assert response.headers["x-request-id"] in caplog.text
    assert "private-query" not in caplog.text
