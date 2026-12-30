"""HTTP 契约与领域服务编排。"""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import ValidationError
from starlette.background import BackgroundTask

from stzb.api import responses as out
from stzb.api.inputs import (
    AttendanceQuery,
    BattleQuery,
    CaptureStart,
    CaptureStop,
    InternalId,
    LineupStatsQuery,
    MumuProbeRequest,
    PlayerTeamQuery,
    RankingQuery,
    ReferenceCreate,
    ReferenceImport,
    ReferenceQuery,
    ReferenceUpdate,
    SeasonClose,
    SeasonCreate,
    SiegeQuery,
)
from stzb.capture.mumu import MumuConnections, find_mumu_connections
from stzb.capture.probe import MumuProbeResult, probe_mumu_connections
from stzb.core.errors import AppError
from stzb.domain.catalog import Data
from stzb.domain.exports import ExportKind
from stzb.domain.services import services

router = APIRouter(
    prefix="/api",
    responses={code: {"model": out.ErrorResponse} for code in (400, 404, 409, 422, 500, 503)},
)


@router.get("/seasons", response_model=out.SeasonList, tags=["赛季"])
def list_seasons(request: Request) -> Data:
    return services(request).seasons.list()


@router.get("/seasons/current", response_model=out.CurrentSeason, tags=["赛季"])
def current_season(request: Request) -> Data:
    return services(request).catalog.current()


@router.post("/seasons", response_model=out.SeasonView, status_code=201, tags=["赛季"])
def create_season(data: SeasonCreate, request: Request) -> Data:
    return services(request).seasons.create(data)


@router.post("/seasons/{season_id}/select", response_model=out.SeasonView, tags=["赛季"])
def select_season(season_id: InternalId, request: Request) -> Data:
    return services(request).seasons.select(season_id)


@router.post(
    "/seasons/{season_id}/close", response_model=out.CloseResult, status_code=202, tags=["赛季"]
)
def close_season(season_id: InternalId, data: SeasonClose, request: Request) -> Data:
    result: Data = services(request).seasons.begin_close(season_id)
    try:
        services(request).capture.stop_for_season(season_id)
    finally:
        # 停止失败时清理任务会持久化失败状态，禁止误报完成。
        services(request).seasons.schedule(season_id)
    return result


@router.get("/seasons/{season_id}/cleanup-preview", response_model=out.ClosePreview, tags=["赛季"])
def cleanup_preview(season_id: InternalId, request: Request) -> Data:
    return services(request).seasons.preview_close(season_id)


@router.get("/references", response_model=out.Page[out.ReferenceView], tags=["资料映射"])
def list_references(request: Request, query: Annotated[ReferenceQuery, Query()]) -> Data:
    return services(request).catalog.references(query)


@router.post("/references", response_model=out.ReferenceView, status_code=201, tags=["资料映射"])
def create_reference(data: ReferenceCreate, request: Request) -> Data:
    return services(request).catalog.create_reference(data)


@router.post(
    "/references/import",
    response_model=out.ReferenceImportResult,
    tags=["资料映射"],
)
def import_references(data: ReferenceImport, request: Request) -> Data:
    return services(request).catalog.import_references(data)


@router.patch("/references/{reference_id}", response_model=out.ReferenceView, tags=["资料映射"])
def update_reference(reference_id: InternalId, data: ReferenceUpdate, request: Request) -> Data:
    return services(request).catalog.update_reference(reference_id, data)


@router.get("/battles", response_model=out.Page[out.BattleSummary], tags=["战报"])
def battles(request: Request, query: Annotated[BattleQuery, Query()]) -> Data:
    return services(request).catalog.battles(query)


@router.get("/battles/{battle_id}", response_model=out.BattleDetail, tags=["战报"])
def battle_detail(battle_id: InternalId, request: Request) -> Data:
    return services(request).catalog.battle_detail(battle_id)


@router.get("/battles/{battle_id}/sources", response_model=out.Sources, tags=["战报"])
def battle_sources(battle_id: InternalId, request: Request) -> Data:
    return services(request).catalog.sources(battle_id)


@router.get("/player-teams", response_model=out.Page[out.PlayerTeamItem], tags=["玩家队伍"])
def player_teams(request: Request, query: Annotated[PlayerTeamQuery, Query()]) -> Data:
    return services(request).catalog.player_teams(query)


@router.get("/player-teams/alliances", response_model=out.PlayerTeamAlliances, tags=["玩家队伍"])
def player_team_alliances(request: Request) -> Data:
    return services(request).catalog.player_team_alliances()


@router.get(
    "/player-teams/{team_id}/battles",
    response_model=out.PlayerTeamBattles,
    tags=["玩家队伍"],
)
def player_team_battles(team_id: InternalId, request: Request) -> Data:
    return services(request).catalog.player_team_battles(team_id)


@router.get("/lineup-stats", response_model=out.LineupStatsPage, tags=["阵容统计"])
def lineup_stats(request: Request, query: Annotated[LineupStatsQuery, Query()]) -> Data:
    return services(request).catalog.lineup_stats(query)


@router.get("/sieges", response_model=out.SiegePage, tags=["攻城"])
def sieges(request: Request, query: Annotated[SiegeQuery, Query()]) -> Data:
    return services(request).catalog.sieges(query)


@router.get("/sieges/{siege_id}", response_model=out.SiegeDetail, tags=["攻城"])
def siege_detail(siege_id: InternalId, request: Request) -> Data:
    return services(request).catalog.siege_detail(siege_id)


@router.get("/sieges/{siege_id}/attendance", response_model=out.AttendanceView, tags=["攻城"])
def attendance(
    siege_id: InternalId, request: Request, query: Annotated[AttendanceQuery, Query()]
) -> Data:
    return services(request).attendance.get(siege_id, query)


@router.get("/rankings", response_model=out.RankingPage, tags=["排行"])
def rankings(request: Request, query: Annotated[RankingQuery, Query()]) -> Data:
    return services(request).attendance.rankings(query)


@router.get("/capture/interfaces", response_model=out.Interfaces, tags=["采集"])
def interfaces(request: Request) -> Data:
    return services(request).capture.interfaces()


@router.get("/capture/mumu-connections", response_model=MumuConnections, tags=["采集"])
def mumu_connections() -> MumuConnections:
    return find_mumu_connections()


@router.post("/capture/mumu-probe", response_model=MumuProbeResult, tags=["采集"])
def mumu_probe(data: MumuProbeRequest, request: Request) -> MumuProbeResult:
    capture = services(request).capture
    if data.interface_name not in {item["name"] for item in capture.interfaces()["items"]}:
        raise AppError("invalid_request", "网卡不在可用列表中")
    return probe_mumu_connections(
        data.interface_name, data.duration, executable=capture.executable()
    )


@router.post("/capture/start", response_model=out.CaptureStarted, status_code=201, tags=["采集"])
def capture_start(data: CaptureStart, request: Request) -> Data:
    return services(request).capture.start(data)


@router.post("/capture/stop", response_model=out.CaptureStopped, tags=["采集"])
def capture_stop(data: CaptureStop, request: Request) -> Data:
    return services(request).capture.stop(data.session_id)


@router.get("/exports/{kind}", tags=["Excel 导出"])
def export(kind: ExportKind, request: Request) -> FileResponse:
    try:
        path, filename, artifact_id = services(request).exports.generate(
            kind, dict(request.query_params)
        )
    except ValidationError:
        raise AppError("invalid_request", "导出筛选参数不合法") from None
    return FileResponse(
        path,
        filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        background=BackgroundTask(services(request).exports.release, path, artifact_id),
    )


@router.get("/events", tags=["实时事件"])
async def events(request: Request) -> StreamingResponse:
    bus = services(request).events
    subscription = bus.subscribe()
    queue = await subscription.__aenter__()

    async def stream() -> AsyncIterator[str]:
        try:
            yield ": connected; reconnect requires REST refresh\n\n"
            while not await request.is_disconnected():
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if item is None:
                    yield "event: resync.required\ndata: {}\n\n"
                    break
                yield item.encode()
        finally:
            await subscription.__aexit__(None, None, None)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
