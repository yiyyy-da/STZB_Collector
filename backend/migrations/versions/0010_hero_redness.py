"""武将红度（进阶次数）：battle_hero 增加 redness，并回填存量战报的 advance 原串。"""

import json
import zlib

from alembic import op
from sqlalchemy import text

revision = "0010_hero_redness"
down_revision = "0009_player_team_troop_backfill"
branch_labels = None
depends_on = None


def _redness(raw: object) -> list[int] | None:
    groups = str(raw).removesuffix(";").split(";")
    if len(groups) != 4:
        return None
    values: list[int] = []
    for group in groups:
        fields = group.split(",")
        if not fields or not fields[0].isdigit() or int(fields[0]) > 5:
            return None
        values.append(int(fields[0]))
    return values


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
    # 已观察的两种封装：[int, [条目...], int] 批量；[[条目...], ...] 增量列表。
    if isinstance(obj, dict):
        return [obj]
    if not isinstance(obj, list):
        return []
    body = obj[1] if len(obj) == 3 and obj and not isinstance(obj[0], list) else obj
    if isinstance(body, dict):
        return [body]
    if not isinstance(body, list):
        return []
    result = []
    for item in body:
        if isinstance(item, dict):
            result.append(item)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            result.append(item[0])
    return result


def _apply(connection: object, battle_key: str, side: str, raw: object) -> None:
    values = _redness(raw)
    if values is None:
        return
    for position_no in (1, 2, 3):
        value = values[position_no] if side == "attack" else values[3 - position_no]
        connection.execute(
            text(
                "UPDATE battle_hero bh"
                " JOIN battle_side bs ON bs.id = bh.battle_side_id"
                " JOIN battle b ON b.id = bs.battle_id"
                " SET bh.redness = :redness"
                " WHERE b.battle_key = :battle_key AND bs.side_code = :side"
                "   AND bh.position_no = :position_no"
            ),
            {
                "redness": value,
                "battle_key": battle_key,
                "side": side,
                "position_no": position_no,
            },
        )


def upgrade() -> None:
    op.execute(
        "ALTER TABLE `battle_hero` ADD COLUMN `redness` TINYINT UNSIGNED NULL AFTER `troop_code`"
    )
    connection = op.get_bind()
    # 回填 2026-11-29 解码前的存量战报。来源一：raw_summary_json.fields 里留存的 advance
    # 原串（持久）；来源二：仍在保留期内的配置消息原始载荷（随保留策略过期，迁移时尽力）。
    rows = connection.execute(
        text(
            "SELECT b.id AS battle_id,"
            " JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json, '$.fields.attack_advance')) AS attack,"
            " JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json, '$.fields.defend_advance')) AS defend"
            " FROM battle b"
            " WHERE JSON_EXTRACT(b.raw_summary_json, '$.fields.attack_advance') IS NOT NULL"
            "    OR JSON_EXTRACT(b.raw_summary_json, '$.fields.defend_advance') IS NOT NULL"
        )
    ).mappings()
    for row in rows:
        for side, raw in (("attack", row["attack"]), ("defend", row["defend"])):
            if not raw:
                continue
            values = _redness(raw)
            if values is None:
                continue
            for position_no in (1, 2, 3):
                value = values[position_no] if side == "attack" else values[3 - position_no]
                connection.execute(
                    text(
                        "UPDATE battle_hero bh"
                        " JOIN battle_side bs ON bs.id = bh.battle_side_id"
                        " SET bh.redness = :redness"
                        " WHERE bs.battle_id = :battle_id AND bs.side_code = :side"
                        "   AND bh.position_no = :position_no"
                    ),
                    {
                        "redness": value,
                        "battle_id": row["battle_id"],
                        "side": side,
                        "position_no": position_no,
                    },
                )
    payloads = connection.execute(
        text(
            "SELECT sm.raw_payload FROM source_message sm"
            " JOIN battle_source_message bsm ON bsm.source_message_id = sm.id"
            " WHERE sm.message_type = 'battle_configuration' AND sm.raw_payload IS NOT NULL"
            " GROUP BY sm.id"
        )
    ).mappings()
    for row in payloads:
        payload = row["raw_payload"]
        if not isinstance(payload, (bytes, bytearray)):
            continue
        obj = _inflate(bytes(payload))
        if obj is None:
            continue
        for entry in _entries(obj):
            battle_key = entry.get("battle_id")
            if battle_key is None:
                continue
            for side in ("attack", "defend"):
                raw = entry.get(f"{side}_advance")
                if raw:
                    _apply(connection, str(battle_key), side, raw)
    # 队伍库快照只存源数据：按来源战报的 battle_hero 重建 heroes JSON 里的红度，
    # 让存量队伍无需等待重新采集即可展示。
    teams = connection.execute(
        text(
            "SELECT pt.id, pt.battle_id, pt.player_ref, pt.player_name, pt.heroes"
            " FROM player_team pt"
            " WHERE pt.battle_id IS NOT NULL AND JSON_VALID(pt.heroes)"
        )
    ).mappings()
    for team in teams:
        heroes = json.loads(team["heroes"]) if isinstance(team["heroes"], str) else team["heroes"]
        if not heroes:
            continue
        sides = (
            connection.execute(
                text(
                    "SELECT id, player_ref, player_name FROM battle_side"
                    " WHERE battle_id = :battle_id"
                ),
                {"battle_id": team["battle_id"]},
            )
            .mappings()
            .all()
        )
        side = None
        if team["player_ref"]:
            side = next((s for s in sides if s["player_ref"] == team["player_ref"]), None)
        if side is None and team["player_name"]:
            named = [s for s in sides if s["player_name"] == team["player_name"]]
            if len(named) == 1:
                side = named[0]
        if side is None:
            continue
        changed = False
        for hero in heroes:
            record = (
                connection.execute(
                    text(
                        "SELECT redness FROM battle_hero"
                        " WHERE battle_side_id = :side_id AND hero_ref = :hero_ref"
                        "   AND position_no = :position_no"
                    ),
                    {
                        "side_id": side["id"],
                        "hero_ref": hero.get("hero_ref"),
                        "position_no": hero.get("position_no"),
                    },
                )
                .mappings()
                .first()
            )
            if record is None:
                continue
            if hero.get("redness") != record["redness"]:
                hero["redness"] = record["redness"]
                changed = True
        if changed:
            connection.execute(
                text("UPDATE player_team SET heroes = :heroes WHERE id = :id"),
                {"heroes": json.dumps(heroes, ensure_ascii=False), "id": team["id"]},
            )


def downgrade() -> None:
    op.execute("ALTER TABLE `battle_hero` DROP COLUMN `redness`")
