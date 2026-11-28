"""API 统一错误；验证失败也不回显原始输入。"""

import logging
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger(__name__)


def exception_frames(exc: BaseException) -> str:
    """只取帧位置（文件:行、函数名）；异常消息和源码行可能携带敏感文本，不进日志。"""
    parts = []
    current = exc.__traceback__
    while current is not None:
        code = current.tb_frame.f_code
        parts.append(f"{code.co_filename}:{current.tb_lineno} in {code.co_name}")
        current = current.tb_next
    return " | ".join(parts)


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None) or uuid4().hex
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or {},
                "request_id": request_id,
            }
        },
        headers={**(headers or {}), "X-Request-ID": request_id},
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def application_error(request: Request, exc: AppError) -> JSONResponse:
        return error_response(request, exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        issues = [{"location": list(issue["loc"]), "type": issue["type"]} for issue in exc.errors()]
        return error_response(
            request, 400, "invalid_request", "参数格式或取值不合法", {"issues": issues}
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "http_error"
        message = "资源不存在" if exc.status_code == 404 else "请求无法处理"
        return error_response(request, exc.status_code, code, message, headers=exc.headers)

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "request_failed request_id=%s exception_type=%s frames=%s",
            getattr(request.state, "request_id", "unknown"),
            type(exc).__name__,
            exception_frames(exc),
        )
        return error_response(request, 500, "internal_error", "服务内部错误，请通过请求编号排查")
