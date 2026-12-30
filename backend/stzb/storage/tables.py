"""与 MySQL 初始化 SQL 一致的 SQLAlchemy Core 表定义。"""

from sqlalchemy import (
    BOOLEAN,
    CHAR,
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    Table,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.mysql import (
    BIGINT,
    BINARY,
    DATETIME,
    INTEGER,
    JSON,
    MEDIUMBLOB,
    SMALLINT,
    TEXT,
    TINYINT,
    VARCHAR,
)
from sqlalchemy.schema import conv

from stzb.storage.base import Base

season = Table(
    "season",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("server_key", VARCHAR(64), nullable=True),
    Column("season_key", VARCHAR(64), nullable=True),
    Column("display_name", VARCHAR(128), nullable=False),
    Column("status", VARCHAR(24), nullable=False, server_default=text("'active'")),
    Column("seq", INTEGER(unsigned=True), nullable=False),
    Column("is_current", BOOLEAN(), nullable=False, server_default=text("0")),
    Column("started_at", DATETIME(fsp=6), nullable=True),
    Column("closed_at", DATETIME(fsp=6), nullable=True),
    Column("cleanup_completed_at", DATETIME(fsp=6), nullable=True),
    Column("context_json", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    CheckConstraint(
        "`status` IN ('active', 'closing', 'closed', 'cleanup_failed')",
        name=conv("chk_season_status"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="区服赛季上下文",
)
Index("idx_season_status_updated", season.c.status, season.c.updated_at)
Index("idx_season_server_season", season.c.server_key, season.c.season_key)

capture_session = Table(
    "capture_session",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=False),
    Column("source_type", VARCHAR(16), nullable=False),
    Column("interface_name", VARCHAR(128), nullable=True),
    Column("input_ref", VARCHAR(512), nullable=True),
    Column("tshark_version", VARCHAR(64), nullable=True),
    Column("status", VARCHAR(16), nullable=False, server_default=text("'starting'")),
    Column("started_at", DATETIME(fsp=6), nullable=False),
    Column("ended_at", DATETIME(fsp=6), nullable=True),
    Column("last_packet_at", DATETIME(fsp=6), nullable=True),
    Column("packet_count", BIGINT(unsigned=True), nullable=False, server_default=text("0")),
    Column("dropped_packet_count", BIGINT(unsigned=True), nullable=True),
    Column("gap_count", BIGINT(unsigned=True), nullable=False, server_default=text("0")),
    Column("error_code", VARCHAR(64), nullable=True),
    Column("error_detail", TEXT(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    ForeignKeyConstraint(
        ["season_id"], ["season.id"], name="fk_capture_season", ondelete="CASCADE"
    ),
    CheckConstraint(
        "`source_type` IN ('realtime', 'offline')", name=conv("chk_capture_source_type")
    ),
    CheckConstraint(
        "`status` IN ('starting', 'running', 'stopped', 'error')", name=conv("chk_capture_status")
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="实时采集或离线回放会话",
)
Index("idx_capture_season_status", capture_session.c.season_id, capture_session.c.status)
Index("idx_capture_season_started", capture_session.c.season_id, capture_session.c.started_at)

source_message = Table(
    "source_message",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=False),
    Column("capture_session_id", BIGINT(unsigned=True), nullable=False),
    Column("source_context_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=True),
    Column("direction", VARCHAR(24), nullable=False),
    Column("connection_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=False),
    Column("frame_no", BIGINT(unsigned=True), nullable=True),
    Column("captured_at", DATETIME(fsp=6), nullable=False),
    Column("message_type", VARCHAR(64), nullable=True),
    Column("payload_sha256", BINARY(32), nullable=False),
    Column("payload_length", INTEGER(unsigned=True), nullable=False),
    Column("parse_status", VARCHAR(16), nullable=False, server_default=text("'captured'")),
    Column("parser_version", VARCHAR(64), nullable=True),
    Column("raw_payload", MEDIUMBLOB(), nullable=True),
    Column("raw_retention_until", DATETIME(fsp=6), nullable=True),
    Column("first_seen_at", DATETIME(fsp=6), nullable=False),
    Column("last_seen_at", DATETIME(fsp=6), nullable=False),
    Column("seen_count", INTEGER(unsigned=True), nullable=False, server_default=text("1")),
    Column("error_code", VARCHAR(64), nullable=True),
    Column("error_detail", TEXT(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    UniqueConstraint(
        "capture_session_id", "direction", "payload_sha256", name="uq_source_session_direction_hash"
    ),
    ForeignKeyConstraint(["season_id"], ["season.id"], name="fk_source_season", ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["capture_session_id"],
        ["capture_session.id"],
        name="fk_source_capture_session",
        ondelete="CASCADE",
    ),
    CheckConstraint(
        "`direction` IN ('server_to_client', 'client_to_server')", name=conv("chk_source_direction")
    ),
    CheckConstraint(
        "`parse_status` IN ('captured', 'decoded', 'parsed', 'partial', 'error', 'ignored')",
        name=conv("chk_source_parse_status"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="解析后的来源消息元数据和受控原始载荷",
)
Index("idx_source_season_captured", source_message.c.season_id, source_message.c.captured_at)
Index(
    "idx_source_type_captured",
    source_message.c.season_id,
    source_message.c.message_type,
    source_message.c.captured_at,
)
Index("idx_source_parse_status", source_message.c.parse_status, source_message.c.last_seen_at)

battle = Table(
    "battle",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=False),
    Column("identity_scope_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=False),
    Column("battle_key", VARCHAR(128, collation="utf8mb4_bin"), nullable=False),
    Column("source_context_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=True),
    Column("identity_status", VARCHAR(16), nullable=False, server_default=text("'unknown'")),
    Column(
        "configuration_status",
        VARCHAR(24),
        nullable=False,
        server_default=text("'configuration_only'"),
    ),
    # 协议 result 原始枚举（进攻方视角）；语义核对：1=攻胜 0=攻败 6=平局，其余待核对。
    Column("result_raw", SMALLINT(), nullable=True),
    Column(
        "result_code",
        VARCHAR(16),
        nullable=False,
        server_default=text("'unknown'"),
    ),
    Column("event_time_utc", DATETIME(fsp=6), nullable=True),
    Column("first_seen_at", DATETIME(fsp=6), nullable=False),
    Column("last_seen_at", DATETIME(fsp=6), nullable=False),
    Column("raw_summary_json", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    UniqueConstraint("season_id", "identity_scope_key", "battle_key", name="uq_battle_identity"),
    ForeignKeyConstraint(["season_id"], ["season.id"], name="fk_battle_season", ondelete="CASCADE"),
    CheckConstraint(
        "`identity_status` IN ('verified', 'unknown', 'conflict')",
        name=conv("chk_battle_identity_status"),
    ),
    CheckConstraint(
        "`configuration_status` IN ('configuration_only', 'detail_only', 'complete', 'conflict')",
        name=conv("chk_battle_configuration_status"),
    ),
    CheckConstraint(
        "`result_code` IN ('attack_win', 'defend_win', 'draw', 'unknown')",
        name=conv("chk_battle_result_code"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="战报主记录",
)
Index("idx_battle_event_time", battle.c.season_id, battle.c.event_time_utc)
Index("idx_battle_last_seen", battle.c.season_id, battle.c.last_seen_at)
Index("idx_battle_configuration_status", battle.c.season_id, battle.c.configuration_status)

battle_source_message = Table(
    "battle_source_message",
    Base.metadata,
    Column("battle_id", BIGINT(unsigned=True), nullable=False),
    Column("source_message_id", BIGINT(unsigned=True), nullable=False),
    Column("relation_type", VARCHAR(16), nullable=False),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    PrimaryKeyConstraint("battle_id", "source_message_id", "relation_type"),
    ForeignKeyConstraint(
        ["battle_id"], ["battle.id"], name="fk_battle_source_battle", ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["source_message_id"],
        ["source_message.id"],
        name="fk_battle_source_message",
        ondelete="CASCADE",
    ),
    CheckConstraint(
        "`relation_type` IN ('configuration', 'detail', 'stat', 'diagnostic')",
        name=conv("chk_battle_source_relation"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="战报与来源消息关联",
)
Index("idx_battle_source_message_source", battle_source_message.c.source_message_id)

battle_side = Table(
    "battle_side",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("battle_id", BIGINT(unsigned=True), nullable=False),
    Column("side_code", VARCHAR(16), nullable=False),
    Column("player_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("player_name", VARCHAR(128), nullable=True),
    Column("alliance_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("alliance_name", VARCHAR(128), nullable=True),
    Column("raw_fields", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    UniqueConstraint("battle_id", "side_code", name="uq_battle_side"),
    ForeignKeyConstraint(
        ["battle_id"], ["battle.id"], name="fk_battle_side_battle", ondelete="CASCADE"
    ),
    CheckConstraint("`side_code` IN ('attack', 'defend')", name=conv("chk_battle_side_code")),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="战报攻守双方",
)
Index("idx_battle_side_player", battle_side.c.player_ref)
Index("idx_battle_side_alliance", battle_side.c.alliance_ref)

battle_hero = Table(
    "battle_hero",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("battle_side_id", BIGINT(unsigned=True), nullable=False),
    Column("position_no", TINYINT(unsigned=True), nullable=False),
    Column("original_index", TINYINT(unsigned=True), nullable=True),
    Column("hero_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=False),
    Column("hero_level", SMALLINT(unsigned=True), nullable=True),
    Column("troop_code", VARCHAR(8), nullable=True),
    Column("redness", TINYINT(unsigned=True), nullable=True),
    Column("treasure_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("position_status", VARCHAR(16), nullable=False, server_default=text("'unknown'")),
    Column("raw_fields", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    UniqueConstraint("battle_side_id", "position_no", name="uq_battle_hero_position"),
    ForeignKeyConstraint(
        ["battle_side_id"], ["battle_side.id"], name="fk_battle_hero_side", ondelete="CASCADE"
    ),
    CheckConstraint(
        "`position_status` IN ('confirmed', 'unknown')",
        name=conv("chk_battle_hero_position_status"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="战斗时武将位置和等级快照",
)
Index("idx_battle_hero_ref", battle_hero.c.hero_ref)

battle_skill = Table(
    "battle_skill",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("battle_hero_id", BIGINT(unsigned=True), nullable=False),
    Column("slot_no", TINYINT(unsigned=True), nullable=False),
    Column("skill_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("skill_level", SMALLINT(unsigned=True), nullable=True),
    Column("slot_status", VARCHAR(20), nullable=False, server_default=text("'unknown'")),
    Column("raw_fields", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    UniqueConstraint("battle_hero_id", "slot_no", name="uq_battle_skill_slot"),
    ForeignKeyConstraint(
        ["battle_hero_id"], ["battle_hero.id"], name="fk_battle_skill_hero", ondelete="CASCADE"
    ),
    CheckConstraint(
        "`slot_status` IN ('configured', 'confirmed_empty', 'unknown')",
        name=conv("chk_battle_skill_slot_status"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="战斗时战法槽位快照",
)
Index("idx_battle_skill_ref", battle_skill.c.skill_ref)

battle_stat = Table(
    "battle_stat",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("battle_hero_id", BIGINT(unsigned=True), nullable=False),
    Column("stat_key", VARCHAR(64, collation="utf8mb4_bin"), nullable=False),
    Column("skill_slot_no", TINYINT(unsigned=True), nullable=True),
    Column("skill_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("activation_count", BIGINT(unsigned=True), nullable=True),
    Column("damage_amount", BIGINT(unsigned=True), nullable=True),
    Column("rescue_amount", BIGINT(unsigned=True), nullable=True),
    Column("stat_status", VARCHAR(16), nullable=False, server_default=text("'unknown'")),
    Column("raw_fragment", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    UniqueConstraint("battle_hero_id", "stat_key", name="uq_battle_stat_key"),
    ForeignKeyConstraint(
        ["battle_hero_id"], ["battle_hero.id"], name="fk_battle_stat_hero", ondelete="CASCADE"
    ),
    CheckConstraint(
        "`stat_status` IN ('verified', 'partial', 'unknown')", name=conv("chk_battle_stat_status")
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="已确认的战法统计",
)
Index("idx_battle_stat_skill", battle_stat.c.skill_ref)

siege_event = Table(
    "siege_event",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=False),
    Column("identity_scope_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=False),
    Column("event_key", VARCHAR(128, collation="utf8mb4_bin"), nullable=False),
    Column("external_event_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("city_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("city_name", VARCHAR(128), nullable=True),
    Column("event_time_utc", DATETIME(fsp=6), nullable=True),
    Column("event_status", VARCHAR(16), nullable=False, server_default=text("'observed'")),
    Column("coverage_status", VARCHAR(16), nullable=False, server_default=text("'unknown'")),
    Column("source_context_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=True),
    Column("first_seen_at", DATETIME(fsp=6), nullable=False),
    Column("last_seen_at", DATETIME(fsp=6), nullable=False),
    Column("raw_fields", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    UniqueConstraint("season_id", "identity_scope_key", "event_key", name="uq_siege_identity"),
    ForeignKeyConstraint(["season_id"], ["season.id"], name="fk_siege_season", ondelete="CASCADE"),
    CheckConstraint(
        "`event_status` IN ('observed', 'partial', 'conflict')", name=conv("chk_siege_event_status")
    ),
    CheckConstraint(
        "`coverage_status` IN ('unknown', 'partial', 'complete')",
        name=conv("chk_siege_coverage_status"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="攻城事件",
)
Index(
    "idx_siege_city_time",
    siege_event.c.season_id,
    siege_event.c.city_ref,
    siege_event.c.event_time_utc,
)
Index("idx_siege_coverage", siege_event.c.season_id, siege_event.c.coverage_status)

siege_source_message = Table(
    "siege_source_message",
    Base.metadata,
    Column("siege_event_id", BIGINT(unsigned=True), nullable=False),
    Column("source_message_id", BIGINT(unsigned=True), nullable=False),
    Column("relation_type", VARCHAR(16), nullable=False),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    PrimaryKeyConstraint("siege_event_id", "source_message_id", "relation_type"),
    ForeignKeyConstraint(
        ["siege_event_id"], ["siege_event.id"], name="fk_siege_source_event", ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["source_message_id"],
        ["source_message.id"],
        name="fk_siege_source_message",
        ondelete="CASCADE",
    ),
    CheckConstraint(
        "`relation_type` IN ('event', 'participant', 'roster', 'diagnostic')",
        name=conv("chk_siege_source_relation"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="攻城事件与来源消息关联",
)
Index("idx_siege_source_message_source", siege_source_message.c.source_message_id)

siege_participation = Table(
    "siege_participation",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("siege_event_id", BIGINT(unsigned=True), nullable=False),
    Column("observation_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=False),
    Column("participant_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("participant_name", VARCHAR(128), nullable=True),
    Column("alliance_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("alliance_name", VARCHAR(128), nullable=True),
    Column("team_ref", VARCHAR(128, collation="utf8mb4_bin"), nullable=True),
    Column("battle_id", BIGINT(unsigned=True), nullable=True),
    Column("observed_at", DATETIME(fsp=6), nullable=False),
    Column("participation_status", VARCHAR(16), nullable=False, server_default=text("'observed'")),
    Column("raw_fields", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    UniqueConstraint(
        "siege_event_id", "observation_key", name="uq_siege_participation_observation"
    ),
    ForeignKeyConstraint(
        ["siege_event_id"],
        ["siege_event.id"],
        name="fk_siege_participation_event",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["battle_id"], ["battle.id"], name="fk_siege_participation_battle", ondelete="SET NULL"
    ),
    CheckConstraint(
        "`participation_status` IN ('observed', 'partial', 'conflict')",
        name=conv("chk_siege_participation_status"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="已观察的攻城参战事实",
)
Index("idx_siege_participant_ref", siege_participation.c.participant_ref)
Index("idx_siege_participation_battle", siege_participation.c.battle_id)

roster_snapshot = Table(
    "roster_snapshot",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=False),
    Column("identity_scope_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=False),
    Column("alliance_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("alliance_name", VARCHAR(128), nullable=True),
    Column("captured_at", DATETIME(fsp=6), nullable=False),
    Column("completeness_status", VARCHAR(16), nullable=False, server_default=text("'unknown'")),
    Column("member_count", INTEGER(unsigned=True), nullable=True),
    Column("source_context_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=True),
    Column("raw_fields", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    ForeignKeyConstraint(["season_id"], ["season.id"], name="fk_roster_season", ondelete="CASCADE"),
    CheckConstraint(
        "`completeness_status` IN ('unknown', 'partial', 'complete')",
        name=conv("chk_roster_completeness"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="同盟成员名单快照",
)
Index(
    "idx_roster_alliance_captured",
    roster_snapshot.c.season_id,
    roster_snapshot.c.alliance_ref,
    roster_snapshot.c.captured_at,
)
Index("idx_roster_completeness", roster_snapshot.c.season_id, roster_snapshot.c.completeness_status)

roster_member = Table(
    "roster_member",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("roster_snapshot_id", BIGINT(unsigned=True), nullable=False),
    Column("member_key", VARCHAR(191, collation="utf8mb4_bin"), nullable=False),
    Column("member_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("member_name", VARCHAR(128), nullable=True),
    Column("alliance_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("alliance_name", VARCHAR(128), nullable=True),
    Column("member_status", VARCHAR(16), nullable=False, server_default=text("'observed'")),
    Column("raw_fields", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    UniqueConstraint("roster_snapshot_id", "member_key", name="uq_roster_member_key"),
    ForeignKeyConstraint(
        ["roster_snapshot_id"],
        ["roster_snapshot.id"],
        name="fk_roster_member_snapshot",
        ondelete="CASCADE",
    ),
    CheckConstraint(
        "`member_status` IN ('observed', 'unknown')", name=conv("chk_roster_member_status")
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="名单快照中的成员",
)
Index("idx_roster_member_ref", roster_member.c.member_ref)

reference_data = Table(
    "reference_data",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("reference_type", VARCHAR(16), nullable=False),
    Column("external_id", VARCHAR(64, collation="utf8mb4_bin"), nullable=False),
    Column("display_name", VARCHAR(128), nullable=False),
    Column("source", VARCHAR(128), nullable=False),
    Column("source_version", VARCHAR(64), nullable=False, server_default=text("'unknown'")),
    Column("status", VARCHAR(16), nullable=False, server_default=text("'unverified'")),
    Column("metadata", JSON(), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    UniqueConstraint(
        "reference_type", "external_id", "source_version", name="uq_reference_version"
    ),
    CheckConstraint(
        "`reference_type` IN ('hero', 'skill', 'other')", name=conv("chk_reference_type")
    ),
    CheckConstraint(
        "`status` IN ('active', 'deprecated', 'unverified')", name=conv("chk_reference_status")
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="武将、战法等资料映射",
)
Index(
    "idx_reference_lookup",
    reference_data.c.reference_type,
    reference_data.c.external_id,
    reference_data.c.status,
)

managed_artifact = Table(
    "managed_artifact",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=True),
    Column("artifact_type", VARCHAR(24), nullable=False),
    Column("file_path", VARCHAR(1024), nullable=False),
    Column("sha256", BINARY(32), nullable=True),
    Column("status", VARCHAR(16), nullable=False, server_default=text("'created'")),
    Column("expires_at", DATETIME(fsp=6), nullable=True),
    Column("deleted_at", DATETIME(fsp=6), nullable=True),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    ForeignKeyConstraint(
        ["season_id"], ["season.id"], name="fk_artifact_season", ondelete="CASCADE"
    ),
    CheckConstraint(
        "`artifact_type` IN ('raw_capture', 'diagnostic', 'export', 'backup')",
        name=conv("chk_artifact_type"),
    ),
    CheckConstraint(
        "`status` IN ('created', 'ready', 'deleting', 'deleted', 'delete_failed')",
        name=conv("chk_artifact_status"),
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="程序管理的原始文件、导出和备份",
)
Index("idx_artifact_season_status", managed_artifact.c.season_id, managed_artifact.c.status)
Index("idx_artifact_expiry", managed_artifact.c.status, managed_artifact.c.expires_at)

team_observation = Table(
    "team_observation",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=False),
    Column("submission_key", BINARY(16), nullable=False),
    Column("player_name", VARCHAR(128), nullable=True),
    Column("team_name", VARCHAR(128), nullable=True),
    Column("heroes", JSON(), nullable=False),
    Column("observed_at", DATETIME(fsp=6), nullable=False),
    Column("image_sha256", BINARY(32), nullable=False),
    Column("ocr_version", VARCHAR(64), nullable=False),
    UniqueConstraint("season_id", "submission_key", name="uq_team_observation_submission"),
    ForeignKeyConstraint(
        ["season_id"], ["season.id"], name="fk_team_observation_season", ondelete="CASCADE"
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="用户核对的当前队伍截图观察记录",
)
Index(
    "idx_team_observation_season_time",
    team_observation.c.season_id,
    team_observation.c.observed_at,
    team_observation.c.id,
)

player_team = Table(
    "player_team",
    Base.metadata,
    Column("id", BIGINT(unsigned=True), nullable=False, primary_key=True, autoincrement=True),
    Column("season_id", BIGINT(unsigned=True), nullable=False),
    Column("identity_key", VARCHAR(192), nullable=False),
    Column("player_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("player_name", VARCHAR(128), nullable=False),
    Column("alliance_name", VARCHAR(128), nullable=True),
    Column("signature_hash", BINARY(32), nullable=False),
    Column("heroes", JSON(), nullable=False),
    Column("battle_id", BIGINT(unsigned=True), nullable=True),
    Column("first_seen_at", DATETIME(fsp=6), nullable=False),
    Column("last_seen_at", DATETIME(fsp=6), nullable=False),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    Column(
        "updated_at",
        DATETIME(fsp=6),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    ),
    UniqueConstraint(
        "season_id", "identity_key", "signature_hash", name="uq_player_team_signature"
    ),
    ForeignKeyConstraint(
        ["season_id"], ["season.id"], name="fk_player_team_season", ondelete="CASCADE"
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="玩家主力队伍库（跨战报按队伍签名去重）",
)
Index("idx_player_team_season_seen", player_team.c.season_id, player_team.c.last_seen_at)

battle_team_participation = Table(
    "battle_team_participation",
    Base.metadata,
    Column("battle_id", BIGINT(unsigned=True), nullable=False),
    Column("player_team_id", BIGINT(unsigned=True), nullable=False),
    Column("battle_side_id", BIGINT(unsigned=True), nullable=False),
    Column(
        "created_at", DATETIME(fsp=6), nullable=False, server_default=text("CURRENT_TIMESTAMP(6)")
    ),
    PrimaryKeyConstraint("battle_id", "player_team_id", name="pk_battle_team_participation"),
    ForeignKeyConstraint(
        ["battle_id"], ["battle.id"], name="fk_battle_participation_battle", ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["player_team_id"],
        ["player_team.id"],
        name="fk_battle_participation_team",
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["battle_side_id"],
        ["battle_side.id"],
        name="fk_battle_participation_side",
        ondelete="CASCADE",
    ),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="队伍参战事实（战报侧满槽阵容匹配队伍库后落库）",
)
Index(
    "idx_battle_participation_team",
    battle_team_participation.c.player_team_id,
    battle_team_participation.c.battle_id,
)

# 阵容胜率统计：全局累计事实表，故意不建任何 season/battle 外键，
# 赛季数据清除（lifecycle）后统计保留。分组口径见 catalog.lineup_* 纯函数。
lineup_group = Table(
    "lineup_group",
    Base.metadata,
    Column("signature", CHAR(16), nullable=False, primary_key=True),
    Column("kind", VARCHAR(16), nullable=False),
    Column("heroes_json", JSON(), nullable=False),
    Column("skills_json", JSON(), nullable=True),
    Column("first_seen_at", DATETIME(fsp=6), nullable=False),
    Column("last_seen_at", DATETIME(fsp=6), nullable=False),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="阵容组合字典（武将组合 / 武将+战法组合版本）",
)

lineup_battle_record = Table(
    "lineup_battle_record",
    Base.metadata,
    Column("season_seq", INTEGER(unsigned=True), nullable=False),
    Column("battle_key", VARCHAR(64, collation="utf8mb4_bin"), nullable=False),
    Column("side_code", VARCHAR(16), nullable=False),
    Column("team_signature", CHAR(16), nullable=False),
    Column("version_signature", CHAR(16), nullable=False),
    Column("result_code", VARCHAR(16), nullable=False),
    Column("player_ref", VARCHAR(64, collation="utf8mb4_bin"), nullable=True),
    Column("player_name", VARCHAR(128), nullable=False),
    Column("first_seen_at", DATETIME(fsp=6), nullable=False),
    Column("last_seen_at", DATETIME(fsp=6), nullable=False),
    PrimaryKeyConstraint("season_seq", "battle_key", "side_code", name="pk_lineup_battle_record"),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_0900_ai_ci",
    comment="阵容参战事实（无 season/battle 外键，跨赛季累计）",
)
Index(
    "idx_lineup_record_team",
    lineup_battle_record.c.team_signature,
    lineup_battle_record.c.version_signature,
)
Index("idx_lineup_record_version", lineup_battle_record.c.version_signature)
