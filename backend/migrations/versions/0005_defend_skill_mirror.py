"""防守方战法组按全局槽位镜像重新挂载到武将。

经自带战法确证（2026-11-28）：魏武之世(200023)在组4归前锋曹操、火兽冲锋(200730)
在组6归大营祝融夫人；黄天余音(200685)在组6归大营张宁、西乡武功(200791)在组4归
前锋朱儁。守方组4~6 与武将列表反向（组4→第3位、组6→第1位），parser-0.6 起按
original_index = 6 - 组号 归属；此前所有版本的存量行都是正序错挂，这里把
守方第1位与第3位武将的战法行互换（中军不动；一侧武将缺失时 join 自然跳过）。
"""

from alembic import op

revision = "0005_defend_skill_mirror"
down_revision = "0004_defend_camp_first_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """UPDATE battle_skill AS bs
JOIN battle_hero AS bh_src ON bs.battle_hero_id = bh_src.id
JOIN battle_side AS bsd ON bh_src.battle_side_id = bsd.id
SET bs.slot_no = bs.slot_no + 100
WHERE bsd.side_code = 'defend'
  AND bh_src.original_index <> 1"""
    )
    op.execute(
        """UPDATE battle_skill AS bs
JOIN battle_hero AS bh_src ON bs.battle_hero_id = bh_src.id
JOIN battle_side AS bsd ON bh_src.battle_side_id = bsd.id
JOIN battle_hero AS bh_dst
  ON bh_dst.battle_side_id = bsd.id
 AND bh_dst.original_index = 2 - bh_src.original_index
SET bs.battle_hero_id = bh_dst.id, bs.slot_no = bs.slot_no - 100
WHERE bsd.side_code = 'defend'
  AND bh_src.original_index <> 1"""
    )


def downgrade() -> None:
    op.execute(
        """UPDATE battle_skill AS bs
JOIN battle_hero AS bh_src ON bs.battle_hero_id = bh_src.id
JOIN battle_side AS bsd ON bh_src.battle_side_id = bsd.id
SET bs.slot_no = bs.slot_no + 100
WHERE bsd.side_code = 'defend'
  AND bh_src.original_index <> 1"""
    )
    op.execute(
        """UPDATE battle_skill AS bs
JOIN battle_hero AS bh_src ON bs.battle_hero_id = bh_src.id
JOIN battle_side AS bsd ON bh_src.battle_side_id = bsd.id
JOIN battle_hero AS bh_dst
  ON bh_dst.battle_side_id = bsd.id
 AND bh_dst.original_index = 2 - bh_src.original_index
SET bs.battle_hero_id = bh_dst.id, bs.slot_no = bs.slot_no - 100
WHERE bsd.side_code = 'defend'
  AND bh_src.original_index <> 1"""
    )
