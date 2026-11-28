"""Playwright 专用空配置服务，不读取真实数据库或启动采集。"""

import uvicorn

from stzb.core.config import Settings
from stzb.main import create_app

app = create_app(Settings(_env_file=None, database_url=None, tshark_path="missing-tshark.exe"))


@app.post("/test/notify")
def notify() -> dict[str, str]:
    """仅此隔离测试服务提供的通知触发器，不属于产品 API。"""
    app.state.services.events.publish("battle.updated", "synthetic-test")
    return {"status": "sent"}


@app.post("/test/disconnect")
async def disconnect() -> dict[str, str]:
    """在同一事件循环轮次填满订阅队列，触发真实 resync.required 和断流。"""
    bus = app.state.services.events
    for _ in range(bus.queue_size + 1):
        bus.publish("battle.updated", "synthetic-overflow")
    return {"status": "disconnected"}


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=8765,
    )
