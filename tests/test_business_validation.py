"""没有数据库时也应先拒绝无效请求，业务请求明确返回依赖错误。"""

import pytest
from httpx import AsyncClient


@pytest.mark.parametrize(
    "path",
    [
        "/api/battles?page_size=101",
        "/api/battles?sort_by=password",
        "/api/battles?event_from=2026-11-17T00:00:00",
        "/api/battles?season_id=18446744073709551616",
        "/api/references?status=made_up",
        "/api/sieges/-1",
        "/api/sieges/1/attendance?roster_snapshot_id=0",
        "/api/lineup-stats?page_size=101",
        "/api/lineup-stats?min_battles=0",
        "/api/lineup-stats?sort_by=password",
    ],
)
async def test_invalid_query_is_400(client: AsyncClient, path: str) -> None:
    response = await client.get(path)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    "path",
    [
        "/api/seasons/current",
        "/api/battles",
        "/api/references",
        "/api/sieges",
        "/api/rankings",
        "/api/lineup-stats",
    ],
)
async def test_database_is_required(client: AsyncClient, path: str) -> None:
    response = await client.get(path)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"


async def test_cleanup_requires_confirmation_and_cannot_retain_old_data(
    client: AsyncClient,
) -> None:
    for data in (
        {"confirm": False},
        {"confirm": True, "delete_raw_messages": False},
        {"confirm": True, "delete_managed_artifacts": False},
    ):
        response = await client.post("/api/seasons/1/close", json=data)
        assert response.status_code == 400


async def test_patch_cannot_change_identity_or_write_null(client: AsyncClient) -> None:
    for data in ({}, {"external_id": "changed"}, {"display_name": None}):
        response = await client.patch("/api/references/1", json=data)
        assert response.status_code == 400


async def test_reference_import_rejects_oversized_and_empty_batch(client: AsyncClient) -> None:
    oversized = [
        {"reference_type": "hero", "external_id": str(index), "display_name": "名"}
        for index in range(5001)
    ]
    for items in (oversized, []):
        response = await client.post(
            "/api/references/import",
            json={"source": "来源", "source_version": "v1", "items": items},
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"
