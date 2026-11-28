"""ASGI 请求编号及受控访问日志，兼容后续 SSE 流。"""

import logging
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stzb.core.errors import error_response, exception_frames

logger = logging.getLogger(__name__)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = perf_counter()
        status_code = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            logger.error(
                "request_failed request_id=%s exception_type=%s frames=%s",
                request_id,
                type(exc).__name__,
                exception_frames(exc),
            )
            if response_started:
                # 流已开始时不能发送第二个响应，关闭流以便客户端重连补查。
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            else:
                response = error_response(
                    Request(scope), 500, "internal_error", "服务内部错误，请通过请求编号排查"
                )
                await response(scope, receive, send_with_id)
        finally:
            logger.info(
                "request_finished request_id=%s method=%s status=%s duration_ms=%.2f",
                request_id,
                scope["method"],
                status_code,
                (perf_counter() - started) * 1000,
            )
