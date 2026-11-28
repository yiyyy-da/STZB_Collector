"""防守方武将位置号统一改为大营优先原序。

经游戏内核对（2026-11-28 三例），双方 *_all_hero_info 均按大营→前锋排列，
战报界面防守方卡片是镜像显示，本站按大营优先原序展示。parser-0.3 时代
存量行与 parser-0.4/0003 产物都带反向位置号，这里统一按
position_no = original_index + 1 重排（唯一键要求两阶段：先 +100 让位）。
"""

from alembic import op

revision = "0004_defend_camp_first_order"
down_revision = "0003_defend_display_position"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = battle_hero.position_no + 100
WHERE battle_side.side_code = 'defend'"""
    )
    op.execute(
        """UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = battle_hero.original_index + 1,
    battle_hero.raw_fields = JSON_SET(
        battle_hero.raw_fields, '$.position_mapping_version', 'roster-camp-first-1')
WHERE battle_side.side_code = 'defend'
  AND battle_hero.position_no > 100"""
    )


def downgrade() -> None:
    op.execute(
        """UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = battle_hero.position_no + 100
WHERE battle_side.side_code = 'defend'"""
    )
    op.execute(
        """UPDATE battle_hero
JOIN battle_side ON battle_hero.battle_side_id = battle_side.id
SET battle_hero.position_no = 3 - battle_hero.original_index,
    battle_hero.raw_fields = JSON_SET(
        battle_hero.raw_fields, '$.position_mapping_version', 'camp-first-order-1')
WHERE battle_side.side_code = 'defend'
  AND battle_hero.position_no > 100"""
    )
