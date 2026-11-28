"""系统与采集状态响应；未知指标保留空值。"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from stzb.core.diagnostics import DependencyStatus


class ServiceStatus(BaseModel):
    status: Literal["ready", "degraded"]
    version: str
    server_time: datetime
    phase: Literal["backend_api"] = "backend_api"


class CaptureStatus(BaseModel):
    status: Literal["starting", "running", "stopped", "error"] = "stopped"
    season_id: str | None = None
    pipeline_status: Literal["packet_count_only", "protocol_decoding"] = "packet_count_only"
    session_id: str | None = None
    source_type: str | None = None
    interface_name: str | None = None
    started_at: datetime | None = None
    last_packet_at: datetime | None = None
    last_message_at: datetime | None = None
    packet_count: int = 0
    dropped_packet_count: int | None = None
    gap_count: int = 0
    last_error: str | None = None
    last_pipeline_error: str | None = None
    capture_filter: str | None = None
    display_filter: str | None = None


class ParserStatus(BaseModel):
    version: str | None = None
    parsed_message_count: int = 0
    partial_message_count: int = 0
    error_message_count: int = 0
    unknown_message_count: int = 0


class StatusResponse(BaseModel):
    service: ServiceStatus
    season: dict[str, Any] | None = None
    season_status: Literal["available", "unavailable"] = "unavailable"
    capture: CaptureStatus
    parser: ParserStatus
    dependencies: dict[str, DependencyStatus]
