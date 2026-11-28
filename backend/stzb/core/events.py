"""提交后进程内通知；有界订阅，溢出关闭连接要求客户端补查。"""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import count
from threading import Lock

from stzb.core.errors import AppError


@dataclass(frozen=True)
class Event:
    id: int
    name: str
    record_id: str
    season_id: str | None
    updated_at: str

    def encode(self) -> str:
        payload = json.dumps(
            {
                "record_id": self.record_id,
                "season_id": self.season_id,
                "updated_at": self.updated_at,
            }
        )
        return f"id: {self.id}\nevent: {self.name}\ndata: {payload}\n\n"


class EventBus:
    def __init__(self, max_clients: int = 32, queue_size: int = 128) -> None:
        self._subscribers: dict[
            int, tuple[asyncio.AbstractEventLoop, asyncio.Queue[Event | None]]
        ] = {}
        self._lock = Lock()
        self._ids = count(1)
        self._tokens = count(1)
        self.max_clients = max_clients
        self.queue_size = queue_size

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[Event | None]]:
        queue: asyncio.Queue[Event | None] = asyncio.Queue(self.queue_size)
        with self._lock:
            if len(self._subscribers) >= self.max_clients:
                raise AppError("event_capacity_exceeded", "实时连接数已达上限", status_code=503)
            token = next(self._tokens)
            self._subscribers[token] = (asyncio.get_running_loop(), queue)
        try:
            yield queue
        finally:
            with self._lock:
                self._subscribers.pop(token, None)

    @staticmethod
    def _deliver(queue: asyncio.Queue[Event | None], event: Event) -> None:
        if queue.full():
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)
        else:
            queue.put_nowait(event)

    def publish(self, name: str, record_id: str, season_id: str | None = None) -> None:
        with self._lock:
            event = Event(
                next(self._ids),
                name,
                record_id,
                season_id,
                datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
            closed = []
            for token, (loop, queue) in self._subscribers.items():
                try:
                    loop.call_soon_threadsafe(self._deliver, queue, event)
                except RuntimeError:
                    closed.append(token)
            for token in closed:
                self._subscribers.pop(token, None)
