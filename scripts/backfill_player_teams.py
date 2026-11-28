"""把既有战报快照回填进玩家队伍库；幂等，可重复执行。"""

import sys

from sqlalchemy import func, select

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
            select(t.battle.c.id, t.battle.c.season_id, t.battle.c.first_seen_at).order_by(
                t.battle.c.id
            )
        ).all()
    for index, (battle_id, season_id, first_seen_at) in enumerate(battles, 1):
        # 逐场独立事务：与在线采集互斥短暂，失败不影响已完成部分。
        with database.transaction() as session:
            ingestor._sync_player_teams(session, int(battle_id), int(season_id), first_seen_at)
        if index % 100 == 0:
            print(f"progress: {index}/{len(battles)}")
    with database.transaction() as session:
        count = session.scalar(select(func.count()).select_from(t.player_team))
    print(f"battles processed: {len(battles)}, player_team rows: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
