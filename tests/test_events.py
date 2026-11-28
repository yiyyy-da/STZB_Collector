"""通知是有界的，并支持后台线程在提交后发布。"""

import asyncio

import pytest

from stzb.core.errors import AppError
from stzb.core.events import EventBus


async def test_thread_publishes_typed_sse_and_releases_subscriber() -> None:
    bus = EventBus(max_clients=1)
    async with bus.subscribe() as queue:
        await asyncio.to_thread(bus.publish, "battle.updated", "9007199254740993", "1")
        event = await asyncio.wait_for(queue.get(), 1)
        assert event is not None
        assert event.record_id == "9007199254740993"
        assert "event: battle.updated" in event.encode()
        with pytest.raises(AppError):
            async with bus.subscribe():
                pass
    async with bus.subscribe():
        pass


async def test_queue_overflow_requests_reconnect() -> None:
    bus = EventBus(queue_size=1)
    async with bus.subscribe() as queue:
        bus.publish("battle.updated", "1", "1")
        bus.publish("battle.updated", "2", "1")
        await asyncio.sleep(0)
        assert await queue.get() is None
