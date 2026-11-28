"""从实际路由生成前端类型所用的 schema，不连接数据库或读取本机配置。"""

import json
from pathlib import Path

from stzb.core.config import PROJECT_ROOT, Settings
from stzb.main import create_app

target: Path = PROJECT_ROOT / ".local" / "openapi.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(
    json.dumps(create_app(Settings(_env_file=None)).openapi(), ensure_ascii=False), encoding="utf-8"
)
