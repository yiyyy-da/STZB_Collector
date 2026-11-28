"""静态页面托管不遮挡 API，缺少构建时明确报错。"""

from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from stzb.core.config import Settings
from stzb.main import create_app


async def test_missing_frontend_build(tmp_path: Path) -> None:
    app = create_app(Settings(_env_file=None, web_dist_dir=tmp_path))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.get("/")
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "frontend_not_built"


async def test_web_assets_and_api_boundaries(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log('test')", encoding="utf-8")
    (tmp_path / "index.html").write_text("<!doctype html><title>test</title>", encoding="utf-8")
    app: FastAPI = create_app(Settings(_env_file=None, web_dist_dir=tmp_path))
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.get("/")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"
        assert (await client.get("/assets/app.js")).status_code == 200
        assert (await client.get("/assets/missing.js")).status_code == 404
        assert (await client.get("/api/missing")).json()["error"]["code"] == "not_found"
        assert (await client.get("/openapi.json")).status_code == 200
        assert (await client.get("/health")).json()["status"] == "ok"
