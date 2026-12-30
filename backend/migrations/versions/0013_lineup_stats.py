"""阵容胜率统计：新建全局累计的组合字典表与参战事实表（无 season/battle 外键，赛季清除后保留）。"""

from alembic import op

revision = "0013_lineup_stats"
down_revision = "0012_battle_result_participation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE `lineup_group` (
  `signature` CHAR(16) NOT NULL,
  `kind` VARCHAR(16) NOT NULL,
  `heroes_json` JSON NOT NULL,
  `skills_json` JSON NULL,
  `first_seen_at` DATETIME(6) NOT NULL,
  `last_seen_at` DATETIME(6) NOT NULL,
  PRIMARY KEY (`signature`)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='阵容组合字典（武将组合 / 武将+战法组合版本）'"""
    )
    op.execute(
        """CREATE TABLE `lineup_battle_record` (
  `season_seq` INT UNSIGNED NOT NULL,
  `battle_key` VARCHAR(64) NOT NULL COLLATE utf8mb4_bin,
  `side_code` VARCHAR(16) NOT NULL,
  `team_signature` CHAR(16) NOT NULL,
  `version_signature` CHAR(16) NOT NULL,
  `result_code` VARCHAR(16) NOT NULL,
  `player_ref` VARCHAR(64) NULL COLLATE utf8mb4_bin,
  `player_name` VARCHAR(128) NOT NULL,
  `first_seen_at` DATETIME(6) NOT NULL,
  `last_seen_at` DATETIME(6) NOT NULL,
  PRIMARY KEY (`season_seq`, `battle_key`, `side_code`),
  KEY `idx_lineup_record_team` (`team_signature`, `version_signature`),
  KEY `idx_lineup_record_version` (`version_signature`)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='阵容参战事实（无 season/battle 外键，跨赛季累计）'"""
    )


def downgrade() -> None:
    op.drop_table("lineup_battle_record")
    op.drop_table("lineup_group")
