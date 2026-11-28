"""系统、依赖和真实采集状态查询。"""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request

from stzb import __version__
from stzb.api.dependencies import get_database
from stzb.api.schemas import CaptureStatus, ParserStatus, ServiceStatus, StatusResponse
from stzb.capture.diagnostics import check_tshark
from stzb.core.config import Settings
from stzb.core.diagnostics import DependencyStatus
from stzb.core.errors import AppError
from stzb.domain.services import services

router = APIRouter(prefix="/api")


@router.get("/status", response_model=StatusResponse, tags=["系统状态"])
def status(request: Request) -> StatusResponse:
    settings: Settings = request.app.state.settings
    dependencies = {
        "database": get_database(request).check(),
        "tshark": check_tshark(settings.tshark_path),
    }
    schema_ready = get_database(request).schema_ready()
    dependencies["schema"] = DependencyStatus(
        status="ready" if schema_ready else "unavailable",
        reason=None if schema_ready else "请先配置 MySQL 并执行 Alembic 迁移",
    )
    season = None
    season_status: Literal["available", "unavailable"] = "unavailable"
    if schema_ready:
        try:
            season = services(request).catalog.current()["season"]
            season_status = "available"
        except AppError:
            dependencies["schema"] = DependencyStatus(
                status="unavailable", reason="业务数据库暂不可用"
            )
    ready = all(item.status == "ready" for item in dependencies.values())
    capture_snapshot = services(request).capture.snapshot()
    return StatusResponse(
        service=ServiceStatus(
            status="ready" if ready else "degraded",
            version=__version__,
            server_time=datetime.now(UTC),
        ),
        season=season,
        season_status=season_status,
        capture=CaptureStatus.model_validate(capture_snapshot),
        parser=ParserStatus(
            version=capture_snapshot["parser_version"],
            parsed_message_count=capture_snapshot["parsed_message_count"],
            partial_message_count=capture_snapshot["partial_message_count"],
            error_message_count=capture_snapshot["error_message_count"],
            unknown_message_count=capture_snapshot["unknown_message_count"],
        ),
        dependencies=dependencies,
    )
