"""把既有战报快照回填进玩家队伍库，并从留档配置载荷补齐胜负列；幂等，可重复执行。"""

import json
import sys
import zlib
from pathlib import Path

from sqlalchemy import func, select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from stzb.core.config import Settings
from stzb.core.events import EventBus
from stzb.domain.catalog import Catalog
from stzb.domain.ingestion import RESULT_CODES, BattleIngestor
from stzb.storage import tables as t
from stzb.storage.database import Database


def _inflate(payload: bytes) -> object:
    start = 0
    while True:
        start = payload.find(b"x", start)
        if start < 0:
            return None
        try:
            return json.loads(zlib.decompress(payload[start:]).decode("utf-8"))
        except Exception:
            start += 1


def _entries(obj: object) -> list[dict]:
    if isinstance(obj, dict):
        return [obj]
    if not isinstance(obj, list):
        return []
    body = obj[1] if len(obj) == 3 and obj and not isinstance(obj[0], list) else obj
    if isinstance(body, dict):
        return [body]
    if isinstance(body, list):
        result = []
        for item in body:
            if isinstance(item, dict):
                result.append(item)
            elif isinstance(item, list) and item and isinstance(item[0], dict):
                result.append(item[0])
        return result
    return []


def refresh_results(database: Database) -> None:
    """胜负以首次观察为准；只补 result_raw 为空的行，覆盖旧代码入库的间隙战报。"""
    with database.transaction() as session:
        payloads = session.execute(
            text(
                "SELECT sm.raw_payload FROM source_message sm"
                " WHERE sm.message_type IN ('battle_configuration', 'battle_batch')"
                "   AND sm.raw_payload IS NOT NULL"
            )
        ).mappings()
        rows = list(payloads)
    seen: set[str] = set()
    for row in rows:
        payload = row["raw_payload"]
        if not isinstance(payload, (bytes, bytearray)):
            continue
        obj = _inflate(bytes(payload))
        if obj is None:
            continue
        for entry in _entries(obj):
            battle_key = entry.get("battle_id")
            raw_value = entry.get("result")
            if battle_key is None or type(raw_value) is not int:
                continue
            key = str(battle_key)
            if key in seen:
                continue
            seen.add(key)
            with database.transaction() as session:
                session.execute(
                    text(
                        "UPDATE battle SET result_raw = :raw"
                        " WHERE battle_key = :battle_key AND result_raw IS NULL"
                    ),
                    {"raw": raw_value, "battle_key": key},
                )
                code = RESULT_CODES.get(raw_value)
                if code is not None:
                    session.execute(
                        text(
                            "UPDATE battle SET result_code = :code"
                            " WHERE battle_key = :battle_key AND result_code = 'unknown'"
                        ),
                        {"code": code, "battle_key": key},
                    )
    print(f"result refresh: {len(rows)} retained payloads, {len(seen)} battle keys")


def prune_participations(database: Database) -> None:
    """参战只保留主力对主力：任一方未命名（守军/NPC）或非满槽的战报整场剔除。"""
    with database.transaction() as session:
        bad = session.execute(
            text(
                "SELECT b.id FROM battle b WHERE EXISTS ("
                " SELECT 1 FROM battle_side s WHERE s.battle_id = b.id AND ("
                "  s.player_name IS NULL"
                "  OR (SELECT COUNT(*) FROM battle_hero h"
                "      WHERE h.battle_side_id = s.id) <> 3"
                "  OR (SELECT COUNT(*) FROM battle_skill sk"
                "      JOIN battle_hero h2 ON sk.battle_hero_id = h2.id"
                "      WHERE h2.battle_side_id = s.id"
                "        AND sk.slot_status = 'configured'"
                "        AND sk.skill_ref IS NOT NULL) <> 9))"
            )
        ).scalars().all()
        if bad:
            session.execute(
                t.battle_team_participation.delete().where(
                    t.battle_team_participation.c.battle_id.in_(bad)
                )
            )
    print(f"participation prune: removed battles: {len(bad)}")


def merge_duplicate_teams(database: Database) -> None:
    """按新签名口径（玩家+三武将+站位）重算 signature_hash，并合并由此产生的重复行。"""
    with database.transaction() as session:
        rows = session.execute(
            select(
                t.player_team.c.id,
                t.player_team.c.season_id,
                t.player_team.c.identity_key,
                t.player_team.c.signature_hash,
                t.player_team.c.heroes,
                t.player_team.c.first_seen_at,
                t.player_team.c.last_seen_at,
            ).order_by(t.player_team.c.id)
        ).mappings().all()
    groups: dict[tuple[int, str, bytes], list] = {}
    for row in rows:
        heroes = row["heroes"]
        if isinstance(heroes, str):
            heroes = json.loads(heroes)
        digest = Catalog.team_signature_hash(heroes)
        groups.setdefault((row["season_id"], row["identity_key"], digest), []).append(
            {**dict(row), "new_sig": digest}
        )
    merged = 0
    for members in groups.values():
        if len(members) == 1:
            only = members[0]
            with database.transaction() as session:
                session.execute(
                    t.player_team.update()
                    .where(t.player_team.c.id == only["id"])
                    .values(signature_hash=only["new_sig"])
                )
            continue
        # 快照与来源战报指针跟随最新观察；首见时间取最早。
        survivor = max(members, key=lambda row: (row["last_seen_at"], row["id"]))
        survivors_except_self = [row for row in members if row["id"] != survivor["id"]]
        with database.transaction() as session:
            session.execute(
                t.player_team.update()
                .where(t.player_team.c.id == survivor["id"])
                .values(
                    signature_hash=survivor["new_sig"],
                    first_seen_at=min(row["first_seen_at"] for row in members),
                    last_seen_at=max(row["last_seen_at"] for row in members),
                )
            )
            for loser in survivors_except_self:
                session.execute(
                    text(
                        "DELETE bp FROM battle_team_participation bp"
                        " JOIN battle_team_participation sp"
                        "  ON sp.battle_id = bp.battle_id AND sp.player_team_id = :survivor"
                        " WHERE bp.player_team_id = :loser"
                    ),
                    {"survivor": survivor["id"], "loser": loser["id"]},
                )
                session.execute(
                    t.battle_team_participation.update()
                    .where(t.battle_team_participation.c.player_team_id == loser["id"])
                    .values(player_team_id=survivor["id"])
                )
                session.execute(
                    t.player_team.delete().where(t.player_team.c.id == loser["id"])
                )
            merged += len(survivors_except_self)
    print(f"team merge: {len(rows)} rows -> {len(groups)} teams, merged away: {merged}")


def main() -> int:
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    settings = Settings()
    url = settings.migration_database_url or settings.database_url
    if url is None:
        print("未配置数据库连接（STZB_DATABASE_URL）", file=sys.stderr)
        return 1
    database = Database(url)
    refresh_results(database)
    prune_participations(database)
    merge_duplicate_teams(database)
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
        participations = session.scalar(
            select(func.count()).select_from(t.battle_team_participation)
        )
    print(
        f"battles processed: {len(battles)}, player_team rows: {count},"
        f" participations: {participations}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
