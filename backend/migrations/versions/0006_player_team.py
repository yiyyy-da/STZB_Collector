"""玩家主力队伍库：跨战报按队伍签名去重，战法变化成新版本。"""

from alembic import op

revision = "0006_player_team"
down_revision = "0005_defend_skill_mirror"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE `player_team` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NOT NULL,
  `identity_key` VARCHAR(192) NOT NULL,
  `player_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `player_name` VARCHAR(128) NOT NULL,
  `alliance_name` VARCHAR(128) NULL,
  `signature_hash` BINARY(32) NOT NULL,
  `heroes` JSON NOT NULL,
  `battle_id` BIGINT UNSIGNED NULL,
  `first_seen_at` DATETIME(6) NOT NULL,
  `last_seen_at` DATETIME(6) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_player_team_signature` (`season_id`, `identity_key`, `signature_hash`),
  KEY `idx_player_team_season_seen` (`season_id`, `last_seen_at`),
  CONSTRAINT `fk_player_team_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='玩家主力队伍库（跨战报按队伍签名去重）'"""
    )


def downgrade() -> None:
    op.drop_table("player_team")
