"""应用工厂；导入模块时不连接数据库、不启动采集。"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from stzb import __version__
from stzb.api.business import router as business_router
from stzb.api.router import router
from stzb.api.screenshots import router as screenshots_router
from stzb.capture.diagnostics import check_tshark
from stzb.capture.service import Capture
from stzb.core.config import Settings
from stzb.core.errors import AppError, register_error_handlers
from stzb.core.events import EventBus
from stzb.core.middleware import RequestContextMiddleware
from stzb.domain.attendance import Attendance
from stzb.domain.catalog import Catalog
from stzb.domain.exports import Exports
from stzb.domain.ingestion import BattleIngestor
from stzb.domain.lifecycle import Seasons
from stzb.domain.observations import Observations
from stzb.domain.services import Services
from stzb.storage.database import Database

logger = logging.getLogger(__name__)


async def _expire_payloads(ingestion: BattleIngestor) -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await run_in_threadpool(ingestion.purge_expired)
        except Exception as exc:
            logger.error("payload_expiry_failed exception_type=%s", type(exc).__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    configuration = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(configuration.database_url)
        app.state.database = database
        events = EventBus(configuration.sse_max_clients, configuration.sse_queue_size)
        catalog = Catalog(database)
        attendance = Attendance(catalog)
        seasons = Seasons(database, events, configuration.data_dir)
        ingestion = BattleIngestor(database, events)
        capture = Capture(database, configuration, events, ingestion)
        app.state.services = Services(
            catalog=catalog,
            seasons=seasons,
            capture=capture,
            attendance=attendance,
            exports=Exports(catalog, attendance, configuration),
            ingestion=ingestion,
            observations=Observations(catalog, events),
            events=events,
        )
        retention_task: asyncio.Task[None] | None = None
        try:
            for name, result in (
                ("database", await run_in_threadpool(database.check)),
                ("tshark", await run_in_threadpool(check_tshark, configuration.tshark_path)),
            ):
                logger.info("dependency_checked name=%s status=%s", name, result.status)
            if await run_in_threadpool(database.schema_ready):
                await run_in_threadpool(ingestion.purge_expired)
                retention_task = asyncio.create_task(_expire_payloads(ingestion))
                await run_in_threadpool(app.state.services.exports.recover)
                await run_in_threadpool(seasons.recover)
            logger.info("service_started phase=backend_api capture=stopped")
            yield
        finally:
            if retention_task is not None:
                retention_task.cancel()
                await asyncio.gather(retention_task, return_exceptions=True)
            try:
                await run_in_threadpool(capture.shutdown)
            finally:
                try:
                    await run_in_threadpool(seasons.shutdown)
                finally:
                    await run_in_threadpool(database.dispose)
            logger.info("service_stopped")

    app = FastAPI(
        title="率土之滨战情网站 API",
        description="本机战情 API；候选解析管线已接入，真实协议与攻城字段仍待样本验证。",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = configuration
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(router)
    app.include_router(business_router)
    app.include_router(screenshots_router)

    @app.get("/health", tags=["进程存活"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    assets = configuration.web_dist_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="web-assets")

    @app.get("/", include_in_schema=False, response_model=None)
    def web_index() -> FileResponse:
        index = configuration.web_dist_dir / "index.html"
        if not index.is_file():
            raise AppError(
                "frontend_not_built",
                "请先在 web 目录执行 npm ci 和 npm run build",
                status_code=503,
            )
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
