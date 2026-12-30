"""队伍胜负统计：battle 增加胜负列，新建队伍参战事实表，并回填留档载荷中的胜负枚举。"""

import json
import zlib

from alembic import op
from sqlalchemy import text

revision = "0012_battle_result_participation"
down_revision = "0011_hero_treasure"
branch_labels = None
depends_on = None

# 协议 result 为进攻方视角枚举；2026-12-30 实战核对：1=攻胜 0=攻败 6=平局，其余留待核对。
RESULT_CODES = {1: "attack_win", 0: "defend_win", 6: "draw"}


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


def _result_code(raw: object) -> str | None:
    return RESULT_CODES.get(raw) if type(raw) is int else None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE `battle`"
        " ADD COLUMN `result_raw` SMALLINT NULL AFTER `configuration_status`,"
        " ADD COLUMN `result_code` VARCHAR(16) NOT NULL DEFAULT 'unknown'"
        "   AFTER `result_raw`,"
        " ADD CONSTRAINT `chk_battle_result_code`"
        "   CHECK (`result_code` IN ('attack_win', 'defend_win', 'draw', 'unknown'))"
    )
    op.execute(
        """CREATE TABLE `battle_team_participation` (
  `battle_id` BIGINT UNSIGNED NOT NULL,
  `player_team_id` BIGINT UNSIGNED NOT NULL,
  `battle_side_id` BIGINT UNSIGNED NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`battle_id`, `player_team_id`),
  KEY `idx_battle_participation_team` (`player_team_id`, `battle_id`),
  CONSTRAINT `fk_battle_participation_battle`
    FOREIGN KEY (`battle_id`) REFERENCES `battle` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_battle_participation_team`
    FOREIGN KEY (`player_team_id`) REFERENCES `player_team` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_battle_participation_side`
    FOREIGN KEY (`battle_side_id`) REFERENCES `battle_side` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='队伍参战事实（战报侧满槽阵容匹配队伍库后落库）'"""
    )
    connection = op.get_bind()
    # 来源一：summary 里已入库的 result（parser 白名单生效后的增量写入）。
    connection.execute(
        text(
            "UPDATE battle SET result_raw = JSON_EXTRACT(raw_summary_json, '$.fields.result'),"
            " result_code = :unknown"
            " WHERE JSON_EXTRACT(raw_summary_json, '$.fields.result') IS NOT NULL"
            "   AND result_raw IS NULL"
        ),
        {"unknown": "unknown"},
    )
    for raw_value, code in RESULT_CODES.items():
        connection.execute(
            text(
                "UPDATE battle SET result_code = :code"
                " WHERE result_raw = :raw AND result_code = :unknown"
            ),
            {"code": code, "raw": raw_value, "unknown": "unknown"},
        )
    # 来源二：仍在保留期内的配置消息原始载荷（随保留策略过期，迁移时尽力回填）。
    payloads = connection.execute(
        text(
            "SELECT sm.raw_payload FROM source_message sm"
            " WHERE sm.message_type = 'battle_configuration' AND sm.raw_payload IS NOT NULL"
        )
    ).mappings()
    seen: set[int] = set()
    for row in payloads:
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
            if int(battle_key) in seen:
                continue
            seen.add(int(battle_key))
            connection.execute(
                text(
                    "UPDATE battle SET result_raw = :raw"
                    " WHERE battle_key = :battle_key AND result_raw IS NULL"
                ),
                {"raw": raw_value, "battle_key": str(battle_key)},
            )
            code = _result_code(raw_value)
            if code is not None:
                connection.execute(
                    text(
                        "UPDATE battle SET result_code = :code"
                        " WHERE battle_key = :battle_key AND result_code = :unknown"
                    ),
                    {"code": code, "battle_key": str(battle_key), "unknown": "unknown"},
                )


def downgrade() -> None:
    op.drop_table("battle_team_participation")
    op.execute(
        "ALTER TABLE `battle`"
        " DROP CONSTRAINT `chk_battle_result_code`,"
        " DROP COLUMN `result_code`,"
        " DROP COLUMN `result_raw`"
    )
