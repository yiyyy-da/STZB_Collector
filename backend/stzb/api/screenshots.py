"""截图识别、预览确认和队伍观察接口。"""

from typing import Annotated

from fastapi import APIRouter, Query, Request
from starlette.concurrency import run_in_threadpool

from stzb.api import responses as out
from stzb.api.inputs import (
    BattleConfigurationConfirmation,
    BattleNicknames,
    InternalId,
    PageQuery,
    TeamObservationCreate,
)
from stzb.core.errors import AppError
from stzb.domain.catalog import Data
from stzb.domain.services import services
from stzb.screenshot import MAX_IMAGE_BYTES, ScreenshotPreview, recognize

router = APIRouter(
    prefix="/api",
    tags=["截图观察"],
    responses={code: {"model": out.ErrorResponse} for code in (400, 404, 409, 413, 415, 500, 503)},
)


@router.post(
    "/screenshots/preview",
    response_model=ScreenshotPreview,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                media_type: {"schema": {"type": "string", "format": "binary"}}
                for media_type in ("image/png", "image/jpeg")
            },
        }
    },
)
async def preview(request: Request) -> ScreenshotPreview:
    media_type = request.headers.get("content-type", "")
    if media_type not in ("image/png", "image/jpeg"):
        raise AppError("unsupported_image", "截图格式必须为 PNG 或 JPEG", status_code=415)
    image = bytearray()
    async for chunk in request.stream():
        if len(image) + len(chunk) > MAX_IMAGE_BYTES:
            raise AppError("image_too_large", "截图超过 8 MB，请裁剪后重试", status_code=413)
        image.extend(chunk)
    return await run_in_threadpool(recognize, bytes(image), media_type)


@router.post("/battles/{battle_id}/screenshot-nicknames", response_model=out.BattleDetail)
def save_nicknames(battle_id: InternalId, data: BattleNicknames, request: Request) -> Data:
    return services(request).observations.add_nicknames(battle_id, data)


@router.post("/battles/{battle_id}/screenshot-configuration", response_model=out.BattleDetail)
def save_configuration(
    battle_id: InternalId, data: BattleConfigurationConfirmation, request: Request
) -> Data:
    return services(request).observations.add_configuration(battle_id, data)


@router.get("/team-observations", response_model=out.Page[out.TeamObservationView])
def list_teams(query: Annotated[PageQuery, Query()], request: Request) -> Data:
    return services(request).observations.list_teams(query)


@router.post("/team-observations", response_model=out.TeamObservationView, status_code=201)
def save_team(data: TeamObservationCreate, request: Request) -> Data:
    return services(request).observations.create_team(data)
