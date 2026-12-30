-- 率土之滨战情网站
-- MySQL 8.0.39 初始化脚本
-- 说明：脚本只创建不存在的对象，不执行 DROP TABLE，不删除已有数据。

CREATE DATABASE IF NOT EXISTS `stzb_battle`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE `stzb_battle`;

SET NAMES utf8mb4 COLLATE utf8mb4_0900_ai_ci;
SET time_zone = '+00:00';
SET SESSION sql_mode = 'STRICT_TRANS_TABLES,NO_ENGINE_SUBSTITUTION';

CREATE TABLE IF NOT EXISTS `season` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `server_key` VARCHAR(64) NULL,
  `season_key` VARCHAR(64) NULL,
  `display_name` VARCHAR(128) NOT NULL,
  `status` VARCHAR(24) NOT NULL DEFAULT 'active',
  `seq` INT UNSIGNED NOT NULL,
  `is_current` TINYINT(1) NOT NULL DEFAULT 0,
  `started_at` DATETIME(6) NULL,
  `closed_at` DATETIME(6) NULL,
  `cleanup_completed_at` DATETIME(6) NULL,
  `context_json` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `idx_season_status_updated` (`status`, `updated_at`),
  KEY `idx_season_server_season` (`server_key`, `season_key`),
  CONSTRAINT `chk_season_status`
    CHECK (`status` IN ('active', 'closing', 'closed', 'cleanup_failed'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='区服赛季上下文';

CREATE TABLE IF NOT EXISTS `capture_session` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NOT NULL,
  `source_type` VARCHAR(16) NOT NULL,
  `interface_name` VARCHAR(128) NULL,
  `input_ref` VARCHAR(512) NULL,
  `tshark_version` VARCHAR(64) NULL,
  `status` VARCHAR(16) NOT NULL DEFAULT 'starting',
  `started_at` DATETIME(6) NOT NULL,
  `ended_at` DATETIME(6) NULL,
  `last_packet_at` DATETIME(6) NULL,
  `packet_count` BIGINT UNSIGNED NOT NULL DEFAULT 0,
  `dropped_packet_count` BIGINT UNSIGNED NULL,
  `gap_count` BIGINT UNSIGNED NOT NULL DEFAULT 0,
  `error_code` VARCHAR(64) NULL,
  `error_detail` TEXT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `idx_capture_season_status` (`season_id`, `status`),
  KEY `idx_capture_season_started` (`season_id`, `started_at`),
  CONSTRAINT `fk_capture_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_capture_source_type`
    CHECK (`source_type` IN ('realtime', 'offline')),
  CONSTRAINT `chk_capture_status`
    CHECK (`status` IN ('starting', 'running', 'stopped', 'error'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='实时采集或离线回放会话';

CREATE TABLE IF NOT EXISTS `source_message` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NOT NULL,
  `capture_session_id` BIGINT UNSIGNED NOT NULL,
  `source_context_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `direction` VARCHAR(24) NOT NULL,
  `connection_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `frame_no` BIGINT UNSIGNED NULL,
  `captured_at` DATETIME(6) NOT NULL,
  `message_type` VARCHAR(64) NULL,
  `payload_sha256` BINARY(32) NOT NULL,
  `payload_length` INT UNSIGNED NOT NULL,
  `parse_status` VARCHAR(16) NOT NULL DEFAULT 'captured',
  `parser_version` VARCHAR(64) NULL,
  `raw_payload` MEDIUMBLOB NULL,
  `raw_retention_until` DATETIME(6) NULL,
  `first_seen_at` DATETIME(6) NOT NULL,
  `last_seen_at` DATETIME(6) NOT NULL,
  `seen_count` INT UNSIGNED NOT NULL DEFAULT 1,
  `error_code` VARCHAR(64) NULL,
  `error_detail` TEXT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_source_session_direction_hash`
    (`capture_session_id`, `direction`, `payload_sha256`),
  KEY `idx_source_season_captured` (`season_id`, `captured_at`),
  KEY `idx_source_type_captured` (`season_id`, `message_type`, `captured_at`),
  KEY `idx_source_parse_status` (`parse_status`, `last_seen_at`),
  CONSTRAINT `fk_source_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_source_capture_session`
    FOREIGN KEY (`capture_session_id`) REFERENCES `capture_session` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_source_direction`
    CHECK (`direction` IN ('server_to_client', 'client_to_server')),
  CONSTRAINT `chk_source_parse_status`
    CHECK (`parse_status` IN ('captured', 'decoded', 'parsed', 'partial', 'error', 'ignored'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='解析后的来源消息元数据和受控原始载荷';

CREATE TABLE IF NOT EXISTS `battle` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NOT NULL,
  `identity_scope_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `battle_key` VARCHAR(128) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `source_context_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `identity_status` VARCHAR(16) NOT NULL DEFAULT 'unknown',
  `configuration_status` VARCHAR(24) NOT NULL DEFAULT 'configuration_only',
  `result_raw` SMALLINT NULL,
  `result_code` VARCHAR(16) NOT NULL DEFAULT 'unknown',
  `event_time_utc` DATETIME(6) NULL,
  `first_seen_at` DATETIME(6) NOT NULL,
  `last_seen_at` DATETIME(6) NOT NULL,
  `raw_summary_json` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_battle_identity`
    (`season_id`, `identity_scope_key`, `battle_key`),
  KEY `idx_battle_event_time` (`season_id`, `event_time_utc`),
  KEY `idx_battle_last_seen` (`season_id`, `last_seen_at`),
  KEY `idx_battle_configuration_status` (`season_id`, `configuration_status`),
  CONSTRAINT `fk_battle_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_battle_identity_status`
    CHECK (`identity_status` IN ('verified', 'unknown', 'conflict')),
  CONSTRAINT `chk_battle_configuration_status`
    CHECK (`configuration_status` IN ('configuration_only', 'detail_only', 'complete', 'conflict')),
  CONSTRAINT `chk_battle_result_code`
    CHECK (`result_code` IN ('attack_win', 'defend_win', 'draw', 'unknown'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='战报主记录';

CREATE TABLE IF NOT EXISTS `battle_source_message` (
  `battle_id` BIGINT UNSIGNED NOT NULL,
  `source_message_id` BIGINT UNSIGNED NOT NULL,
  `relation_type` VARCHAR(16) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`battle_id`, `source_message_id`, `relation_type`),
  KEY `idx_battle_source_message_source` (`source_message_id`),
  CONSTRAINT `fk_battle_source_battle`
    FOREIGN KEY (`battle_id`) REFERENCES `battle` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_battle_source_message`
    FOREIGN KEY (`source_message_id`) REFERENCES `source_message` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_battle_source_relation`
    CHECK (`relation_type` IN ('configuration', 'detail', 'stat', 'diagnostic'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='战报与来源消息关联';

CREATE TABLE IF NOT EXISTS `battle_side` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `battle_id` BIGINT UNSIGNED NOT NULL,
  `side_code` VARCHAR(16) NOT NULL,
  `player_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `player_name` VARCHAR(128) NULL,
  `alliance_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `alliance_name` VARCHAR(128) NULL,
  `raw_fields` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_battle_side` (`battle_id`, `side_code`),
  KEY `idx_battle_side_player` (`player_ref`),
  KEY `idx_battle_side_alliance` (`alliance_ref`),
  CONSTRAINT `fk_battle_side_battle`
    FOREIGN KEY (`battle_id`) REFERENCES `battle` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_battle_side_code`
    CHECK (`side_code` IN ('attack', 'defend'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='战报攻守双方';

CREATE TABLE IF NOT EXISTS `battle_hero` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `battle_side_id` BIGINT UNSIGNED NOT NULL,
  `position_no` TINYINT UNSIGNED NOT NULL,
  `original_index` TINYINT UNSIGNED NULL,
  `hero_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `hero_level` SMALLINT UNSIGNED NULL,
  `treasure_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `position_status` VARCHAR(16) NOT NULL DEFAULT 'unknown',
  `raw_fields` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_battle_hero_position` (`battle_side_id`, `position_no`),
  KEY `idx_battle_hero_ref` (`hero_ref`),
  CONSTRAINT `fk_battle_hero_side`
    FOREIGN KEY (`battle_side_id`) REFERENCES `battle_side` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_battle_hero_position_status`
    CHECK (`position_status` IN ('confirmed', 'unknown'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='战斗时武将位置和等级快照';

CREATE TABLE IF NOT EXISTS `battle_skill` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `battle_hero_id` BIGINT UNSIGNED NOT NULL,
  `slot_no` TINYINT UNSIGNED NOT NULL,
  `skill_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `skill_level` SMALLINT UNSIGNED NULL,
  `slot_status` VARCHAR(20) NOT NULL DEFAULT 'unknown',
  `raw_fields` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_battle_skill_slot` (`battle_hero_id`, `slot_no`),
  KEY `idx_battle_skill_ref` (`skill_ref`),
  CONSTRAINT `fk_battle_skill_hero`
    FOREIGN KEY (`battle_hero_id`) REFERENCES `battle_hero` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_battle_skill_slot_status`
    CHECK (`slot_status` IN ('configured', 'confirmed_empty', 'unknown'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='战斗时战法槽位快照';

CREATE TABLE IF NOT EXISTS `battle_stat` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `battle_hero_id` BIGINT UNSIGNED NOT NULL,
  `stat_key` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `skill_slot_no` TINYINT UNSIGNED NULL,
  `skill_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `activation_count` BIGINT UNSIGNED NULL,
  `damage_amount` BIGINT UNSIGNED NULL,
  `rescue_amount` BIGINT UNSIGNED NULL,
  `stat_status` VARCHAR(16) NOT NULL DEFAULT 'unknown',
  `raw_fragment` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_battle_stat_key` (`battle_hero_id`, `stat_key`),
  KEY `idx_battle_stat_skill` (`skill_ref`),
  CONSTRAINT `fk_battle_stat_hero`
    FOREIGN KEY (`battle_hero_id`) REFERENCES `battle_hero` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_battle_stat_status`
    CHECK (`stat_status` IN ('verified', 'partial', 'unknown'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='已确认的战法统计';

CREATE TABLE IF NOT EXISTS `siege_event` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NOT NULL,
  `identity_scope_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `event_key` VARCHAR(128) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `external_event_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `city_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `city_name` VARCHAR(128) NULL,
  `event_time_utc` DATETIME(6) NULL,
  `event_status` VARCHAR(16) NOT NULL DEFAULT 'observed',
  `coverage_status` VARCHAR(16) NOT NULL DEFAULT 'unknown',
  `source_context_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `first_seen_at` DATETIME(6) NOT NULL,
  `last_seen_at` DATETIME(6) NOT NULL,
  `raw_fields` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_siege_identity` (`season_id`, `identity_scope_key`, `event_key`),
  KEY `idx_siege_city_time` (`season_id`, `city_ref`, `event_time_utc`),
  KEY `idx_siege_coverage` (`season_id`, `coverage_status`),
  CONSTRAINT `fk_siege_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_siege_event_status`
    CHECK (`event_status` IN ('observed', 'partial', 'conflict')),
  CONSTRAINT `chk_siege_coverage_status`
    CHECK (`coverage_status` IN ('unknown', 'partial', 'complete'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='攻城事件';

CREATE TABLE IF NOT EXISTS `siege_source_message` (
  `siege_event_id` BIGINT UNSIGNED NOT NULL,
  `source_message_id` BIGINT UNSIGNED NOT NULL,
  `relation_type` VARCHAR(16) NOT NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`siege_event_id`, `source_message_id`, `relation_type`),
  KEY `idx_siege_source_message_source` (`source_message_id`),
  CONSTRAINT `fk_siege_source_event`
    FOREIGN KEY (`siege_event_id`) REFERENCES `siege_event` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_siege_source_message`
    FOREIGN KEY (`source_message_id`) REFERENCES `source_message` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_siege_source_relation`
    CHECK (`relation_type` IN ('event', 'participant', 'roster', 'diagnostic'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='攻城事件与来源消息关联';

CREATE TABLE IF NOT EXISTS `siege_participation` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `siege_event_id` BIGINT UNSIGNED NOT NULL,
  `observation_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `participant_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `participant_name` VARCHAR(128) NULL,
  `alliance_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `alliance_name` VARCHAR(128) NULL,
  `team_ref` VARCHAR(128) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `battle_id` BIGINT UNSIGNED NULL,
  `observed_at` DATETIME(6) NOT NULL,
  `participation_status` VARCHAR(16) NOT NULL DEFAULT 'observed',
  `raw_fields` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_siege_participation_observation` (`siege_event_id`, `observation_key`),
  KEY `idx_siege_participant_ref` (`participant_ref`),
  KEY `idx_siege_participation_battle` (`battle_id`),
  CONSTRAINT `fk_siege_participation_event`
    FOREIGN KEY (`siege_event_id`) REFERENCES `siege_event` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_siege_participation_battle`
    FOREIGN KEY (`battle_id`) REFERENCES `battle` (`id`) ON DELETE SET NULL,
  CONSTRAINT `chk_siege_participation_status`
    CHECK (`participation_status` IN ('observed', 'partial', 'conflict'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='已观察的攻城参战事实';

CREATE TABLE IF NOT EXISTS `roster_snapshot` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NOT NULL,
  `identity_scope_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `alliance_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `alliance_name` VARCHAR(128) NULL,
  `captured_at` DATETIME(6) NOT NULL,
  `completeness_status` VARCHAR(16) NOT NULL DEFAULT 'unknown',
  `member_count` INT UNSIGNED NULL,
  `source_context_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `raw_fields` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `idx_roster_alliance_captured` (`season_id`, `alliance_ref`, `captured_at`),
  KEY `idx_roster_completeness` (`season_id`, `completeness_status`),
  CONSTRAINT `fk_roster_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_roster_completeness`
    CHECK (`completeness_status` IN ('unknown', 'partial', 'complete'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='同盟成员名单快照';

CREATE TABLE IF NOT EXISTS `roster_member` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `roster_snapshot_id` BIGINT UNSIGNED NOT NULL,
  `member_key` VARCHAR(191) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `member_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `member_name` VARCHAR(128) NULL,
  `alliance_ref` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NULL,
  `alliance_name` VARCHAR(128) NULL,
  `member_status` VARCHAR(16) NOT NULL DEFAULT 'observed',
  `raw_fields` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_roster_member_key` (`roster_snapshot_id`, `member_key`),
  KEY `idx_roster_member_ref` (`member_ref`),
  CONSTRAINT `fk_roster_member_snapshot`
    FOREIGN KEY (`roster_snapshot_id`) REFERENCES `roster_snapshot` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_roster_member_status`
    CHECK (`member_status` IN ('observed', 'unknown'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='名单快照中的成员';

CREATE TABLE IF NOT EXISTS `reference_data` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `reference_type` VARCHAR(16) NOT NULL,
  `external_id` VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  `display_name` VARCHAR(128) NOT NULL,
  `source` VARCHAR(128) NOT NULL,
  `source_version` VARCHAR(64) NOT NULL DEFAULT 'unknown',
  `status` VARCHAR(16) NOT NULL DEFAULT 'unverified',
  `metadata` JSON NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_reference_version`
    (`reference_type`, `external_id`, `source_version`),
  KEY `idx_reference_lookup` (`reference_type`, `external_id`, `status`),
  CONSTRAINT `chk_reference_type`
    CHECK (`reference_type` IN ('hero', 'skill', 'other')),
  CONSTRAINT `chk_reference_status`
    CHECK (`status` IN ('active', 'deprecated', 'unverified'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='武将、战法等资料映射';

CREATE TABLE IF NOT EXISTS `managed_artifact` (
  `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  `season_id` BIGINT UNSIGNED NULL,
  `artifact_type` VARCHAR(24) NOT NULL,
  `file_path` VARCHAR(1024) NOT NULL,
  `sha256` BINARY(32) NULL,
  `status` VARCHAR(16) NOT NULL DEFAULT 'created',
  `expires_at` DATETIME(6) NULL,
  `deleted_at` DATETIME(6) NULL,
  `created_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  `updated_at` DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (`id`),
  KEY `idx_artifact_season_status` (`season_id`, `status`),
  KEY `idx_artifact_expiry` (`status`, `expires_at`),
  CONSTRAINT `fk_artifact_season`
    FOREIGN KEY (`season_id`) REFERENCES `season` (`id`) ON DELETE CASCADE,
  CONSTRAINT `chk_artifact_type`
    CHECK (`artifact_type` IN ('raw_capture', 'diagnostic', 'export', 'backup')),
  CONSTRAINT `chk_artifact_status`
    CHECK (`status` IN ('created', 'ready', 'deleting', 'deleted', 'delete_failed'))
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_0900_ai_ci
  COMMENT='程序管理的原始文件、导出和备份';

CREATE TABLE IF NOT EXISTS `team_observation` (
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
  COMMENT='用户核对的当前队伍截图观察记录';

CREATE TABLE IF NOT EXISTS `player_team` (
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
  COMMENT='玩家主力队伍库（跨战报按队伍签名去重）';

CREATE TABLE IF NOT EXISTS `battle_team_participation` (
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
  COMMENT='队伍参战事实（战报侧满槽阵容匹配队伍库后落库）';

CREATE TABLE IF NOT EXISTS `lineup_group` (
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
  COMMENT='阵容组合字典（武将组合 / 武将+战法组合版本）';

CREATE TABLE IF NOT EXISTS `lineup_battle_record` (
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
  COMMENT='阵容参战事实（无 season/battle 外键，跨赛季累计）';

-- 说明：
-- 1. 赛季业务写入由应用事务控制；同一时间只有一个 active 赛季。
-- 2. 出勤、排行和战报摘要使用业务查询实时计算，不在初始化脚本中固化为物化结果。
-- 3. 赛季清理前先将 season.status 更新为 closing，停止采集并等待写入完成。
-- 4. lineup_group / lineup_battle_record 故意不建 season/battle 外键，赛季数据清除后阵容胜率统计保留。
