"""把既有战报回填进阵容胜率事实表（跨赛季累计）；复用在线入库同一判定路径，幂等，可重复执行。"""

import sys
from pathlib import Path

from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from stzb.core.config import Settings
from stzb.core.events import EventBus
from stzb.domain.ingestion import BattleIngestor
from stzb.storage import tables as t
from stzb.storage.database import Database


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    settings = Settings()
    url = settings.migration_database_url or settings.database_url
    if url is None:
        print("未配置数据库连接（STZB_DATABASE_URL）", file=sys.stderr)
        return 1
    database = Database(url)
    ingestor = BattleIngestor(database, EventBus())
    with database.transaction() as session:
        battles = session.execute(
            select(t.battle.c.id, t.battle.c.season_id, t.battle.c.last_seen_at).order_by(
                t.battle.c.id
            )
        ).all()
    for index, (battle_id, season_id, last_seen_at) in enumerate(battles, 1):
        # _sync_player_teams 内含 decisive/NPC 门禁与阵容事实写入，逐场独立事务。
        with database.transaction() as session:
            ingestor._sync_player_teams(session, int(battle_id), int(season_id), last_seen_at)
        if index % 100 == 0:
            print(f"progress: {index}/{len(battles)}")
    with database.transaction() as session:
        facts = session.scalar(select(func.count()).select_from(t.lineup_battle_record))
        groups = session.scalar(select(func.count()).select_from(t.lineup_group))
    print(f"battles processed: {len(battles)}, lineup facts: {facts}, lineup groups: {groups}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
