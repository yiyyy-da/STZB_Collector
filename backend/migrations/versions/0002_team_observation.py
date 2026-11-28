"""保存用户确认的队伍截图观察。"""

from alembic import op

revision = "0002_team_observation"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE `team_observation` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NOT NULL,
  `submission_key` BINARY(16) NOT NULL,
  `player_name` VARCHAR(128) NULL,
  `team_name` VARCHAR(128) NULL,
  `heroes` JSON NOT NULL,
  `observed_at` DATETIME(6) NOT NULL,
  `image_sha256` BINARY(32) NOT NULL,
  `ocr_version` VARCHAR(64) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_team_observation_submission` (`season_id`, `submission_key`),
  KEY `idx_team_observation_season_time` (`season_id`, `observed_at`, `id`),
  CONSTRAINT `fk_team_observation_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
  COMMENT='用户核对的当前队伍截图观察记录'"""
    )


def downgrade() -> None:
    op.drop_table("team_observation")
