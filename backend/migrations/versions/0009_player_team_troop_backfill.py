"""队伍库快照兵种回填：heroes JSON 补 troop_code，并把旧代码写入的字典基础兵种还原为源数据。"""

import json

from alembic import op
from sqlalchemy import text

revision = "0009_player_team_troop_backfill"
down_revision = "0008_hero_troop_code"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    # 旧入库代码把字典基础兵种（骑/步/弓）写进了快照 troop_type，查询端会误标为截图来源并
    # 阻断出战兵种码解码；此处按来源战报的 battle_hero 重建两个源字段（码 + 截图补录值）。
    teams = connection.execute(text(
        "SELECT pt.id, pt.battle_id, pt.player_ref, pt.player_name, pt.heroes"
        " FROM player_team pt"
        " WHERE pt.battle_id IS NOT NULL AND JSON_VALID(pt.heroes)"
    )).mappings()
    for team in teams:
        heroes = json.loads(team["heroes"]) if isinstance(team["heroes"], str) else team["heroes"]
        if not heroes:
            continue
        sides = connection.execute(text(
            "SELECT id, player_ref, player_name FROM battle_side WHERE battle_id = :battle_id"
        ), {"battle_id": team["battle_id"]}).mappings().all()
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
            record = connection.execute(text(
                "SELECT troop_code, raw_fields FROM battle_hero"
                " WHERE battle_side_id = :side_id AND hero_ref = :hero_ref"
                "   AND position_no = :position_no"
            ), {
                "side_id": side["id"],
                "hero_ref": hero.get("hero_ref"),
                "position_no": hero.get("position_no"),
            }).mappings().first()
            if record is None:
                continue
            raw = record["raw_fields"]
            snapshot = (json.loads(raw) if isinstance(raw, str) else raw or {}).get(
                "_screenshot_configuration"
            ) or {}
            code = record["troop_code"]
            screenshot_type = snapshot.get("troop_type")
            if hero.get("troop_code") != code or hero.get("troop_type") != screenshot_type:
                hero["troop_code"] = code
                hero["troop_type"] = screenshot_type
                changed = True
        if changed:
            connection.execute(text(
                "UPDATE player_team SET heroes = :heroes WHERE id = :id"
            ), {"heroes": json.dumps(heroes, ensure_ascii=False), "id": team["id"]})


def downgrade() -> None:
    pass
