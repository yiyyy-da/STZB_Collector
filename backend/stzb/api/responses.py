"""业务响应契约，供 OpenAPI 与前端生成类型。"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, JsonValue

from stzb.api.inputs import BattleHeroFields, ObservedHero


class SeasonView(BaseModel):
    id: str
    server_key: str | None
    season_key: str | None
    display_name: str
    status: Literal["active", "closing", "closed", "cleanup_failed"]
    seq: int
    is_current: bool
    started_at: datetime | None
    closed_at: datetime | None
    cleanup_completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    context_json: dict[str, JsonValue]
    cleanup: dict[str, JsonValue] | None = None


class SeasonList(BaseModel):
    items: list[SeasonView]


class CurrentSeason(BaseModel):
    season: SeasonView | None


class CloseResult(BaseModel):
    season_id: str
    status: Literal["closing"]
    cleanup_task_id: str
    estimated_counts: dict[str, int]


class ClosePreview(BaseModel):
    season_id: str
    status: Literal["active", "closing", "closed", "cleanup_failed"]
    estimated_counts: dict[str, int]


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    page_size: int
    updated_at: datetime
    season: SeasonView | None


class ReferenceImportConflict(BaseModel):
    reference_type: Literal["hero", "skill", "other"]
    external_id: str
    existing_name: str
    imported_name: str


class ReferenceImportResult(BaseModel):
    total: int
    inserted: int
    reactivated: int
    skipped_duplicate: int
    skipped_conflict: int
    conflicts: list[ReferenceImportConflict]


class ReferenceView(BaseModel):
    id: str
    reference_type: Literal["hero", "skill", "other"]
    external_id: str
    display_name: str
    source: str
    source_version: str
    status: Literal["active", "deprecated", "unverified"]
    metadata: dict[str, JsonValue] | None
    created_at: datetime
    updated_at: datetime


class BattleView(BaseModel):
    id: str
    season_id: str
    identity_scope_key: str
    battle_key: str
    identity_status: Literal["verified", "unknown", "conflict"]
    configuration_status: Literal["configuration_only", "detail_only", "complete", "conflict"]
    event_time_utc: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime


class SkillView(BaseModel):
    id: str
    battle_hero_id: str
    slot_no: int
    skill_ref: str | None
    skill_name: str | None
    skill_level: int | None
    slot_status: Literal["configured", "confirmed_empty", "unknown"]


class StatView(BaseModel):
    id: str
    battle_hero_id: str
    stat_key: str
    skill_slot_no: int | None
    skill_ref: str | None
    activation_count: int | None
    damage_amount: int | None
    rescue_amount: int | None
    stat_status: Literal["verified", "partial", "unknown"]


class ScreenshotNickname(BaseModel):
    confirmed_at: datetime
    image_sha256: str
    ocr_version: str


class ConfigurationSource(ScreenshotNickname):
    fields: list[str]


class ScreenshotConfiguration(BattleHeroFields):
    sources: list[ConfigurationSource]


TroopTypeSource = Literal["screenshot", "battle", "dictionary"]


class BattleHeroSummary(BaseModel):
    id: str
    hero_ref: str
    hero_name: str | None
    hero_level: int | None
    position_no: int
    position_status: Literal["confirmed", "unknown"]
    troop_code: str | None = None
    redness: int | None = None
    troop_type: str | None = None
    troop_type_source: TroopTypeSource | None = None
    treasure_ref: str | None = None
    treasure_name: str | None = None
    screenshot_configuration: ScreenshotConfiguration | None = None
    skills: list[SkillView]


class SideSummary(BaseModel):
    player_name: str | None
    alliance_name: str | None = None
    hero_count: int | None
    is_npc: bool = False
    heroes: list[BattleHeroSummary] = Field(default_factory=list)


class BattleSummary(BattleView):
    season_seq: int
    attack_summary: SideSummary
    defend_summary: SideSummary


class HeroView(BaseModel):
    id: str
    battle_side_id: str
    position_no: int
    original_index: int | None
    hero_ref: str
    hero_name: str | None
    hero_level: int | None
    position_status: Literal["confirmed", "unknown"]
    troop_code: str | None = None
    redness: int | None = None
    troop_type: str | None = None
    troop_type_source: TroopTypeSource | None = None
    treasure_ref: str | None = None
    treasure_name: str | None = None
    screenshot_configuration: ScreenshotConfiguration | None = None
    skills: list[SkillView]
    stats: list[StatView]


class SideView(BaseModel):
    id: str
    battle_id: str
    side_code: Literal["attack", "defend"]
    player_ref: str | None
    player_name: str | None
    is_npc: bool = False
    screenshot_nickname: ScreenshotNickname | None = None
    alliance_ref: str | None
    alliance_name: str | None
    heroes: list[HeroView]


class TeamObservationView(BaseModel):
    id: str
    season_id: str
    player_name: str | None
    team_name: str | None
    heroes: list[ObservedHero]
    observed_at: datetime
    image_sha256: str
    ocr_version: str


class PlayerTeamSkillView(BaseModel):
    slot_no: int
    skill_ref: str | None
    skill_name: str | None
    skill_level: int | None
    slot_status: Literal["configured", "confirmed_empty", "unknown"]


class PlayerTeamHeroView(BaseModel):
    position_no: int
    position_status: Literal["confirmed", "unknown"] | None
    hero_ref: str | None
    hero_name: str | None
    hero_level: int | None
    troop_code: str | None = None
    redness: int | None = None
    troop_type: str | None = None
    troop_type_source: TroopTypeSource | None = None
    treasure_ref: str | None = None
    treasure_name: str | None = None
    skills: list[PlayerTeamSkillView]


class BattleStats(BaseModel):
    battles: int
    wins: int
    losses: int
    draws: int
    # 分母均为全部参战场次（含平局与未核对）；尚无场次时为 None。
    win_rate: float | None
    draw_rate: float | None


class PlayerTeamItem(BaseModel):
    source: Literal["battle", "team_observation"]
    observed_at: datetime
    player_name: str | None
    alliance_name: str | None = None
    team_name: str | None
    side_code: Literal["attack", "defend"] | None
    team_id: str | None = None
    battle_id: str | None
    battle_key: str | None
    battle_stats: BattleStats | None = None
    heroes: list[PlayerTeamHeroView]


class PlayerTeamBattleItem(BaseModel):
    battle_id: str
    battle_key: str
    occurred_at: datetime
    side_code: Literal["attack", "defend"]
    result_code: Literal["attack_win", "defend_win", "draw", "unknown"]
    team_result: Literal["win", "loss", "draw", "unknown"]
    opponent_name: str | None
    opponent_alliance: str | None = None


class PlayerTeamBattles(BaseModel):
    items: list[PlayerTeamBattleItem]
    season: SeasonView | None


class PlayerTeamAllianceItem(BaseModel):
    alliance_name: str
    team_count: int
    player_count: int


class PlayerTeamAlliances(BaseModel):
    items: list[PlayerTeamAllianceItem]
    updated_at: datetime
    season: SeasonView | None


class LineupVersionItem(BaseModel):
    signature: str
    # 跨玩家聚合的战斗时刻阵容；等级/红度/宝物/兵种不参与统计，恒为 null。
    heroes: list[PlayerTeamHeroView]
    battle_stats: BattleStats
    player_count: int
    season_count: int
    last_seen_at: datetime | None


class LineupTeamItem(BaseModel):
    signature: str
    heroes: list[PlayerTeamHeroView]
    battle_stats: BattleStats
    player_count: int
    season_count: int
    last_seen_at: datetime | None
    versions: list[LineupVersionItem]


class LineupStatsPage(Page[LineupTeamItem]):
    pass


class SourceView(BaseModel):
    id: str
    source_message_id: str | None = None
    capture_session_id: str
    season_id: str
    direction: Literal["server_to_client", "client_to_server"]
    captured_at: datetime
    relation_type: str
    payload_sha256: str
    payload_length: int
    parse_status: Literal["captured", "decoded", "parsed", "partial", "error", "ignored"]
    parser_version: str | None
    first_seen_at: datetime
    last_seen_at: datetime
    seen_count: int
    error_code: str | None


class Sources(BaseModel):
    items: list[SourceView]


class BattleDetail(BattleView):
    season: SeasonView | None
    sides: list[SideView]
    sources: list[SourceView]


class SiegeView(BaseModel):
    id: str
    season_id: str
    identity_scope_key: str
    event_key: str
    external_event_ref: str | None
    city_ref: str | None
    city_name: str | None
    event_time_utc: datetime | None
    event_status: Literal["observed", "partial", "conflict"]
    coverage_status: Literal["unknown", "partial", "complete"]
    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime


class SiegeSummary(SiegeView):
    observed_participant_count: int | None
    observed_team_count: int | None


class SiegePage(Page[SiegeSummary]):
    validation_status: Literal["awaiting_real_samples"]
    coverage_status: Literal["unknown"]


class ParticipationView(BaseModel):
    id: str
    siege_event_id: str
    participant_ref: str | None
    participant_name: str | None
    alliance_ref: str | None
    alliance_name: str | None
    team_ref: str | None
    battle_id: str | None
    observed_at: datetime
    participation_status: Literal["observed", "partial", "conflict"]


class CoverageView(BaseModel):
    observed_participant_count: int | None
    observed_team_count: int | None
    explanation: str


class SiegeDetail(SiegeView):
    participations: list[ParticipationView]
    sources: list[SourceView]
    coverage: CoverageView


class AttendanceMember(BaseModel):
    member_ref: str | None
    member_name: str | None
    attendance_status: Literal["present", "unknown", "absent"]
    matched_participation_ids: list[str]


class AttendanceView(BaseModel):
    siege_event_id: str
    roster_snapshot_id: str | None
    roster_captured_at: datetime | None
    roster_completeness: Literal["unknown", "partial", "complete"]
    event_coverage: Literal["unknown", "partial", "complete"]
    validation_status: Literal["awaiting_real_samples"]
    attendance_rate: float | None
    attendance_rate_status: Literal["unavailable"]
    members: list[AttendanceMember]
    observed_participations: list[ParticipationView]
    explanation: str


class RankingScope(BaseModel):
    season_id: str | None
    coverage_status: str
    deduplication: str
    updated_at: datetime


class RankingItem(BaseModel):
    rank: int
    subject_ref: str
    subject_name: str | None
    value: int


class RankingPage(Page[RankingItem]):
    status: Literal["unavailable"]
    dimension: Literal["player", "alliance", "city"]
    metric: Literal["observed_event_count", "confirmed_team_count", "observed_member_count"]
    reason: str
    scope: RankingScope


class InterfaceView(BaseModel):
    name: str
    display_name: str
    address: str | None
    is_up: bool | None
    capture_available: bool | None
    error: str | None


class Interfaces(BaseModel):
    items: list[InterfaceView]
    explanation: str


class CaptureStarted(BaseModel):
    session_id: str
    status: Literal["starting"]
    started_at: datetime


class CaptureStopped(BaseModel):
    session_id: str
    status: Literal["stopped"]
    ended_at: datetime


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict[str, JsonValue] = Field(default_factory=dict)
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
