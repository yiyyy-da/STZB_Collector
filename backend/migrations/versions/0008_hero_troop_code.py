"""武将出战兵种编码：battle_hero 增加 troop_code，并回填存量战报的 hero_type 原串。"""

from alembic import op
from sqlalchemy import text

revision = "0008_hero_troop_code"
down_revision = "0007_season_selection"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE `battle_hero` ADD COLUMN `troop_code` VARCHAR(8) NULL "
               "AFTER `hero_level`")
    # 回填 2026-11-29 解码前的存量战报：hero_type 原串在 raw_summary_json.fields。
    # 攻方串 = [冗位0, 大营, 中军, 前锋]；守方串 = [前锋, 中军, 大营, 冗位0]（镜像）。
    connection = op.get_bind()
    rows = connection.execute(text(
        "SELECT b.id AS battle_id,"
        " JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json, '$.fields.attack_hero_type')) AS attack,"
        " JSON_UNQUOTE(JSON_EXTRACT(b.raw_summary_json, '$.fields.defend_hero_type')) AS defend"
        " FROM battle b"
        " WHERE JSON_EXTRACT(b.raw_summary_json, '$.fields.attack_hero_type') IS NOT NULL"
        "    OR JSON_EXTRACT(b.raw_summary_json, '$.fields.defend_hero_type') IS NOT NULL"
    )).mappings()
    for row in rows:
        for side, raw in (("attack", row["attack"]), ("defend", row["defend"])):
            if not raw:
                continue
            tokens = str(raw).split(",")
            if len(tokens) != 5 or tokens[4] != "":
                continue
            if not all(t.isdigit() and 0 < len(t) <= 6 for t in tokens[:4]):
                continue
            for position_no in (1, 2, 3):
                code = tokens[position_no] if side == "attack" else tokens[3 - position_no]
                connection.execute(text(
                    "UPDATE battle_hero bh"
                    " JOIN battle_side bs ON bs.id = bh.battle_side_id"
                    " SET bh.troop_code = :code"
                    " WHERE bs.battle_id = :battle_id AND bs.side_code = :side"
                    "   AND bh.position_no = :position_no"
                ), {
                    "code": code,
                    "battle_id": row["battle_id"],
                    "side": side,
                    "position_no": position_no,
                })


def downgrade() -> None:
    op.execute("ALTER TABLE `battle_hero` DROP COLUMN `troop_code`")
