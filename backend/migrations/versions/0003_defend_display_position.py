"""修复存量防守方武将展示位置号。

协议里双方 *_all_hero_info 都按大营→前锋排列，战报界面防守方显示顺序相反；
parser-0.4 起对所有防守方阵容统一按 3-original_index 反转 position_no。
存量行（raw_fields 无 position_mapping_version，即非已核对样本）按同规则重排，
唯一键 (battle_side_id, position_no) 要求两阶段交换：先整体 +100 让位，再镜像回来。
"""

from alembic import op

revision = "0003_defend_display_position"
down_revision = "0002_team_observation"
branch_labels = None
depends_on = None

_UNMAPPED = "JSON_EXTRACT(battle_hero.raw_fields, '$.position_mapping_version') IS NULL"


def upgrade() -> None:
    op.execute(
        f"""UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = battle_hero.position_no + 100
WHERE battle_side.side_code = 'defend' AND {_UNMAPPED}"""
    )
    op.execute(
        """UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = 104 - battle_hero.position_no,
    battle_hero.raw_fields = JSON_SET(
        battle_hero.raw_fields, '$.position_mapping_version', 'camp-first-order-1')
WHERE battle_side.side_code = 'defend'
  AND battle_hero.position_no > 100
  AND JSON_EXTRACT(battle_hero.raw_fields, '$.position_mapping_version') IS NULL"""
    )


def downgrade() -> None:
    op.execute(
        """UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = battle_hero.position_no + 100
WHERE battle_side.side_code = 'defend'
  AND JSON_EXTRACT(battle_hero.raw_fields, '$.position_mapping_version') = 'camp-first-order-1'"""
    )
    op.execute(
        """UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = 104 - battle_hero.position_no,
    battle_hero.raw_fields = JSON_REMOVE(
        battle_hero.raw_fields, '$.position_mapping_version')
WHERE battle_side.side_code = 'defend'
  AND battle_hero.position_no > 100
  AND JSON_EXTRACT(battle_hero.raw_fields, '$.position_mapping_version') = 'camp-first-order-1'"""
    )
