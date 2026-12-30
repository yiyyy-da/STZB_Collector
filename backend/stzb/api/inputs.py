"""请求契约；内部 ID 为十进制字符串，时间必须携带时区。"""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue, model_validator

from stzb.screenshot import OcrVersion

InternalId = Annotated[
    str,
    Field(pattern=r"^[1-9][0-9]{0,19}$"),
    AfterValidator(lambda value: value if int(value) <= 18446744073709551615 else _invalid_id()),
]


def _invalid_id() -> str:
    raise ValueError("ID 超出 BIGINT UNSIGNED 范围")


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PageQuery(InputModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


ScreenName = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")]
ScreenLevel = Annotated[int, Field(strict=True, ge=0, le=65535)]
BattlePosition = Literal["camp", "center", "vanguard"]


class ScreenshotConfirmation(InputModel):
    confirm: Literal[True]
    image_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    ocr_version: OcrVersion


class BattleNicknames(ScreenshotConfirmation):
    attack: ScreenName | None = None
    defend: ScreenName | None = None

    @model_validator(mode="after")
    def has_nickname(self) -> "BattleNicknames":
        if self.attack is None and self.defend is None:
            raise ValueError("至少确认一方昵称")
        return self


class BattleHeroFields(InputModel):
    hero_name: ScreenName | None = None
    position: BattlePosition | None = None
    treasure_name: ScreenName | None = None
    troop_type: ScreenName | None = None
    skill_1: ScreenName | None = None
    skill_2: ScreenName | None = None
    skill_3: ScreenName | None = None


class BattleHeroConfirmation(BattleHeroFields):
    hero_id: InternalId

    @model_validator(mode="after")
    def has_configuration(self) -> "BattleHeroConfirmation":
        if not self.model_dump(exclude={"hero_id"}, exclude_none=True):
            raise ValueError("至少确认一个武将字段")
        return self


class BattleConfigurationConfirmation(ScreenshotConfirmation):
    side_code: Literal["attack", "defend"]
    player_name: ScreenName | None = None
    heroes: list[BattleHeroConfirmation] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def unique_heroes(self) -> "BattleConfigurationConfirmation":
        if not self.player_name and not self.heroes:
            raise ValueError("至少确认一个阵容字段")
        if len({hero.hero_id for hero in self.heroes}) != len(self.heroes):
            raise ValueError("同一个武将快照重复提交")
        return self


class ObservedSkill(InputModel):
    slot: int = Field(ge=1, le=3, strict=True)
    name: ScreenName
    level: ScreenLevel | None = None


class ObservedHero(InputModel):
    position: int = Field(ge=1, le=3, strict=True)
    name: ScreenName
    level: ScreenLevel | None = None
    skills: list[ObservedSkill] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def unique_slots(self) -> "ObservedHero":
        if len({skill.slot for skill in self.skills}) != len(self.skills):
            raise ValueError("战法槽位重复")
        return self


class TeamObservationCreate(ScreenshotConfirmation):
    season_id: InternalId
    submission_id: UUID
    player_name: ScreenName | None = None
    team_name: ScreenName | None = None
    heroes: list[ObservedHero] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def unique_positions(self) -> "TeamObservationCreate":
        if len({hero.position for hero in self.heroes}) != len(self.heroes):
            raise ValueError("武将位置重复")
        return self


class SeasonCreate(InputModel):
    server_key: str | None = Field(default=None, min_length=1, max_length=64)
    season_key: str | None = Field(default=None, min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    context_json: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def reserved_context(self) -> "SeasonCreate":
        if any(key.startswith("_") for key in self.context_json):
            raise ValueError("下划线开头的上下文字段为系统保留")
        return self


class SeasonClose(InputModel):
    confirm: Literal[True]
    delete_raw_messages: Literal[True] = True
    delete_managed_artifacts: Literal[True] = True


class ReferenceCreate(InputModel):
    reference_type: Literal["hero", "skill", "other"]
    external_id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=128)
    source_version: str = Field(default="unknown", min_length=1, max_length=64)
    status: Literal["active", "deprecated", "unverified"] = "unverified"
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class ReferenceImportItem(InputModel):
    reference_type: Literal["hero", "skill", "other"]
    external_id: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class ReferenceImport(InputModel):
    items: list[ReferenceImportItem] = Field(min_length=1, max_length=5000)
    source: str = Field(min_length=1, max_length=128)
    source_version: str = Field(min_length=1, max_length=64)
    status: Literal["active", "deprecated", "unverified"] = "active"


class ReferenceUpdate(InputModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    source_version: str | None = Field(default=None, min_length=1, max_length=64)
    status: Literal["active", "deprecated", "unverified"] | None = None
    metadata: dict[str, JsonValue] | None = None

    @model_validator(mode="after")
    def nonempty_patch(self) -> "ReferenceUpdate":
        if not self.model_fields_set:
            raise ValueError("更新内容不能为空")
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("更新字段不能为 null")
        return self


class ReferenceQuery(PageQuery):
    reference_type: Literal["hero", "skill", "other"] | None = None
    external_id: str | None = Field(default=None, max_length=64)
    display_name: str | None = Field(default=None, max_length=128)
    status: Literal["active", "deprecated", "unverified"] | None = None


class TimeQuery(PageQuery):
    season_id: InternalId | None = None
    event_from: datetime | None = None
    event_to: datetime | None = None

    @model_validator(mode="after")
    def validate_times(self) -> "TimeQuery":
        for prefix in ("event", "captured"):
            start = getattr(self, prefix + "_from", None)
            end = getattr(self, prefix + "_to", None)
            for value in (start, end):
                if value is not None and value.tzinfo is None:
                    raise ValueError("时间必须包含 UTC 或时区偏移")
            if start is not None and end is not None and start > end:
                raise ValueError("开始时间不能晚于结束时间")
        return self


class BattleQuery(TimeQuery):
    battle_key: str | None = Field(default=None, max_length=128)
    hero_ref: str | None = Field(default=None, max_length=64)
    skill_ref: str | None = Field(default=None, max_length=64)
    configuration_status: (
        Literal["configuration_only", "detail_only", "complete", "conflict"] | None
    ) = None
    identity_status: Literal["verified", "unknown", "conflict"] | None = None
    # true=仅含 NPC 守军侧的战报；false=仅攻守双方均为玩家的战报。
    has_npc: bool | None = None
    captured_from: datetime | None = None
    captured_to: datetime | None = None
    sort_by: Literal["first_seen_at", "last_seen_at", "event_time_utc"] = "last_seen_at"
    sort_order: Literal["asc", "desc"] = "desc"


class PlayerTeamQuery(PageQuery):
    # 不带筛选即查询当前赛季全部同盟与全部玩家的队伍。
    player_name: ScreenName | None = None
    alliance_name: ScreenName | None = None


class LineupStatsQuery(PageQuery):
    # 跨赛季全量统计；不带筛选即查询全部阵容组合（含已清除赛季的累计数据）。
    hero_name: ScreenName | None = None
    min_battles: int = Field(default=1, ge=1, le=100000)
    sort_by: Literal["battles", "win_rate", "draw_rate"] = "battles"


class SiegeQuery(TimeQuery):
    city_ref: str | None = Field(default=None, max_length=64)
    city_name: str | None = Field(default=None, max_length=128)
    event_status: Literal["observed", "partial", "conflict"] | None = None
    coverage_status: Literal["unknown", "partial", "complete"] | None = None


class RankingQuery(TimeQuery):
    dimension: Literal["player", "alliance", "city"] = "player"
    metric: Literal["observed_event_count", "confirmed_team_count", "observed_member_count"] = (
        "observed_event_count"
    )
    alliance_ref: str | None = Field(default=None, max_length=64)
    city_ref: str | None = Field(default=None, max_length=64)


class AttendanceQuery(InputModel):
    roster_snapshot_id: InternalId | None = None
    alliance_ref: str | None = Field(default=None, max_length=64)


class CaptureStart(InputModel):
    season_id: InternalId
    source_type: Literal["realtime", "offline"] = "realtime"
    interface_name: str | None = Field(default=None, min_length=1, max_length=128)
    input_ref: str | None = Field(default=None, min_length=1, max_length=512)
    connection_filter: dict[str, Annotated[str, Field(max_length=2048)]] = Field(
        default_factory=dict
    )
    raw_retention_minutes: int = Field(default=60, ge=0, le=1440)

    @model_validator(mode="after")
    def check_source(self) -> "CaptureStart":
        if self.source_type == "realtime" and (not self.interface_name or self.input_ref):
            raise ValueError("实时采集必须提供网卡且不能指定输入文件")
        if self.source_type == "offline" and (not self.input_ref or self.interface_name):
            raise ValueError("离线回放必须提供输入文件且不能指定网卡")
        if set(self.connection_filter) - {"display_filter", "capture_filter"}:
            raise ValueError("仅支持 display_filter 和 capture_filter 筛选")
        if (
            self.source_type == "offline"
            and self.connection_filter.get("capture_filter", "").strip()
        ):
            raise ValueError("离线回放请使用 display_filter，capture_filter 仅适用于实时网卡")
        return self


class CaptureStop(InputModel):
    session_id: InternalId


class MumuProbeRequest(InputModel):
    interface_name: str = Field(min_length=1, max_length=128)
    duration: int = Field(default=10, ge=5, le=30)


def db_time(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)
