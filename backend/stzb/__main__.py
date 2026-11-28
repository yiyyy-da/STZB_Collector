"""python -m stzb / stzb-server 启动入口。"""

import uvicorn

from stzb.core.config import Settings
from stzb.core.logging import configure_logging


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "stzb.main:create_app",
        factory=True,
        host="127.0.0.1",
        port=settings.port,
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
