"""武将出战宝物：battle_hero 增加 treasure_ref，并回填存量战报的 gear_info 原串。"""

import json
import zlib

from alembic import op
from sqlalchemy import text

revision = "0011_hero_treasure"
down_revision = "0010_hero_redness"
branch_labels = None
depends_on = None


def _gear_groups(raw: object) -> list[list[str]] | None:
    groups = str(raw).removesuffix(";").split(";")
    if len(groups) != 4:
        return None
    result: list[list[str]] = []
    for group in groups:
        fields = group.split(",")
        if len(fields) != 3 or not all(field.isdigit() and len(field) <= 6 for field in fields):
            return None
        result.append(fields)
    return result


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
    if isinstance(body, list):
        result = []
        for item in body:
            if isinstance(item, dict):
                result.append(item)
            elif isinstance(item, list) and item and isinstance(item[0], dict):
                result.append(item[0])
        return result
    return []


def _apply_key(connection: object, battle_key: str, side: str, raw: object) -> None:
    values = _gear_groups(raw)
    if values is None:
        return
    for position_no in (1, 2, 3):
        group = values[position_no] if side == "attack" else values[3 - position_no]
        connection.execute(
            text(
                "UPDATE battle_hero bh"
                " JOIN battle_side bs ON bs.id = bh.battle_side_id"
                " JOIN battle b ON b.id = bs.battle_id"
                " SET bh.treasure_ref = :treasure, bh.raw_fields = JSON_SET("
                "     COALESCE(bh.raw_fields, JSON_OBJECT()), '$.gear_values',"
                "     CAST(:values AS JSON))"
                " WHERE b.battle_key = :battle_key AND bs.side_code = :side"
                "   AND bh.position_no = :position_no"
                "   AND bh.treasure_ref IS NULL"
            ),
            {
                "treasure": group[0] if group[0] != "0" else None,
                "values": json.dumps(group),
                "battle_key": battle_key,
                "side": side,
                "position_no": position_no,
            },
        )


def upgrade() -> None:
    op.execute(
        "ALTER TABLE `battle_hero` ADD COLUMN `treasure_ref` VARCHAR(64) CHARACTER SET utf8mb4"
        " COLLATE utf8mb4_bin NULL AFTER `redness`"
    )
    connection = op.get_bind()
    # 回填 2026-12-30 解码前的存量战报。来源一：raw_summary_json.fields 里留存的 gear_info
    # 原串（持久）；来源二：仍在保留期内的配置消息原始载荷（随保留策略过期，迁移时尽力）。
    rows = connection.execute(
        text(
            "SELECT b.id AS battle_id, b.battle_key AS battle_key,"
            " COALESCE(JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json,"
            "   '$.fields.attacker_gear_info')),"
            "  JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json,"
            "   '$.fields.attack_gear_info'))) AS attack,"
            " COALESCE(JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json,"
            "   '$.fields.defender_gear_info')),"
            "  JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json,"
            "   '$.fields.defend_gear_info'))) AS defend"
            " FROM battle b"
            " WHERE JSON_EXTRACT(b.raw_summary_json, '$.fields.attacker_gear_info') IS NOT NULL"
            "    OR JSON_EXTRACT(b.raw_summary_json, '$.fields.attack_gear_info') IS NOT NULL"
            "    OR JSON_EXTRACT(b.raw_summary_json, '$.fields.defender_gear_info') IS NOT NULL"
            "    OR JSON_EXTRACT(b.raw_summary_json, '$.fields.defend_gear_info') IS NOT NULL"
        )
    ).mappings()
    for row in rows:
        for side, raw in (("attack", row["attack"]), ("defend", row["defend"])):
            if raw:
                _apply_key(connection, str(row["battle_key"]), side, raw)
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
            # 协议键前缀是 attacker_/defender_（与 *_force 同族），不是 attack_/defend_。
            for side, prefix in (("attack", "attacker"), ("defend", "defender")):
                raw = entry.get(f"{prefix}_gear_info")
                if raw:
                    _apply_key(connection, str(battle_key), side, raw)
    # 队伍库快照只存源数据：按来源战报的 battle_hero 补 heroes JSON 里的宝物引用，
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
                        "SELECT treasure_ref FROM battle_hero"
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
            if hero.get("treasure_ref") != record["treasure_ref"]:
                hero["treasure_ref"] = record["treasure_ref"]
                changed = True
        if changed:
            connection.execute(
                text("UPDATE player_team SET heroes = :heroes WHERE id = :id"),
                {"heroes": json.dumps(heroes, ensure_ascii=False), "id": team["id"]},
            )


def downgrade() -> None:
    op.execute("ALTER TABLE `battle_hero` DROP COLUMN `treasure_ref`")
