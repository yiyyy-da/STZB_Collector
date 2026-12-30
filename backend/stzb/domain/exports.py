"""按查询结果生成受管 XLSX，文本始终以字符串单元格写入。"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from pydantic import TypeAdapter
from sqlalchemy import select, update

from stzb.api.inputs import (
    AttendanceQuery,
    BattleQuery,
    InternalId,
    PlayerTeamQuery,
    RankingQuery,
    SiegeQuery,
)
from stzb.core.config import Settings
from stzb.core.errors import AppError
from stzb.core.files import managed_path
from stzb.domain.attendance import Attendance
from stzb.domain.catalog import Catalog, Data, now, require
from stzb.storage import tables as t

ExportKind = Literal["battles", "sieges", "attendance", "rankings", "player_teams"]
logger = logging.getLogger(__name__)

ValueTransform = Callable[[Any], Any]
Column = tuple[str, str, ValueTransform | None]

VALUE_LABELS = {
    "verified": "已核实",
    "unknown": "未知",
    "conflict": "冲突",
    "configuration_only": "仅配置（缺详情）",
    "detail_only": "仅详情（缺配置）",
    "complete": "完整",
    "observed": "观察记录",
    "partial": "部分数据",
    "present": "已确认参战",
    "absent": "缺勤",
}

FIELD_LABELS = {
    "battle_key": "战报编号",
    "player_name": "玩家名称",
    "alliance_name": "同盟",
    "hero_ref": "武将ID",
    "skill_ref": "战法ID",
    "configuration_status": "配置完整性",
    "identity_status": "身份状态",
    "captured_from": "采集开始",
    "captured_to": "采集结束",
    "season_id": "赛季",
    "siege_id": "攻城事件",
    "city_ref": "城市标识",
    "event_status": "事件状态",
    "coverage_status": "覆盖状态",
    "alliance_ref": "同盟标识",
    "roster_snapshot_id": "名单快照ID",
    "sort_by": "排序字段",
    "sort_order": "排序方向",
    "dimension": "排行维度",
    "metric": "排行指标",
}


def _enum(value: Any) -> Any:
    return VALUE_LABELS.get(value, value) if isinstance(value, str) else value


def _season(value: Any) -> Any:
    return f"S{value}" if value is not None else None


def _join_ids(value: Any) -> Any:
    return "、".join(str(item) for item in value) if isinstance(value, list) else value


EXPORT_COLUMNS: dict[ExportKind, list[Column]] = {
    "battles": [
        ("赛季", "season_seq", _season),
        ("战报编号", "battle_key", None),
        ("进攻方玩家", "attack_summary.player_name", None),
        ("进攻方同盟", "attack_summary.alliance_name", None),
        ("进攻方武将数", "attack_summary.hero_count", None),
        ("防守方玩家", "defend_summary.player_name", None),
        ("防守方同盟", "defend_summary.alliance_name", None),
        ("防守方武将数", "defend_summary.hero_count", None),
        ("配置完整性", "configuration_status", _enum),
        ("身份状态", "identity_status", _enum),
        ("事件时间（须核实）", "event_time_utc", None),
        ("首次采集", "first_seen_at", None),
        ("最近采集", "last_seen_at", None),
        ("战报ID", "id", None),
    ],
    "sieges": [
        ("赛季", "season_seq", _season),
        ("城市名称", "city_name", None),
        ("城市标识", "city_ref", None),
        ("事件编号", "event_key", None),
        ("事件状态", "event_status", _enum),
        ("覆盖状态", "coverage_status", _enum),
        ("事件时间（须核实）", "event_time_utc", None),
        ("已观察参战人数", "observed_participant_count", None),
        ("已观察队伍数", "observed_team_count", None),
        ("首次采集", "first_seen_at", None),
        ("最近采集", "last_seen_at", None),
        ("事件ID", "id", None),
    ],
    "attendance": [
        ("成员名称", "member_name", None),
        ("成员标识", "member_ref", None),
        ("出勤状态", "attendance_status", _enum),
        ("匹配到的参战记录", "matched_participation_ids", _join_ids),
    ],
    "rankings": [],
}

TEAM_EXPORT_HEADERS = [
    "赛季",
    "玩家名称",
    "同盟",
    "武将名称",
    "武将等级",
    "兵种",
    "宝物",
    "战法槽1",
    "战法槽2",
    "战法槽3",
]


def _name_or_id(name: str | None, ref: str | None) -> str:
    if name:
        return name
    return f"ID {ref}" if ref else "未知"


def _skill_text(skill: dict[str, Any] | None) -> str:
    if skill is None:
        return "未记录"
    if skill["slot_status"] == "confirmed_empty":
        return "已确认空槽"
    name = _name_or_id(skill["skill_name"], skill["skill_ref"])
    level = skill["skill_level"]
    return f"{name} {level}级" if level is not None else name


def _treasure_text(hero: dict[str, Any]) -> str | None:
    name = hero.get("treasure_name")
    if isinstance(name, str) and name:
        return name
    ref = hero.get("treasure_ref")
    if isinstance(ref, str) and ref:
        return f"ID {ref}"
    return None


def team_export_rows(items: list[Data], season_seq: int | None) -> list[list[Any]]:
    season = f"S{season_seq}" if season_seq is not None else None
    # 同名玩家的所有队伍行相邻；稳定排序保留原有的近期优先顺序。
    ordered = sorted(
        items, key=lambda item: (item["player_name"] is None, item["player_name"] or "")
    )
    blocks: list[list[list[Any]]] = []
    for item in ordered:
        common = [season, item["player_name"], item.get("alliance_name")]
        heroes = item["heroes"]
        if not heroes:
            blocks.append([common + [None] * 7])
            continue
        block = []
        for hero in heroes:
            skills = {skill["slot_no"]: skill for skill in hero["skills"]}
            block.append(
                common
                + [
                    _name_or_id(hero["hero_name"], hero["hero_ref"]),
                    hero["hero_level"],
                    hero.get("troop_type"),
                    _treasure_text(hero),
                    _skill_text(skills.get(1)),
                    _skill_text(skills.get(2)),
                    _skill_text(skills.get(3)),
                ]
            )
        blocks.append(block)
    rows: list[list[Any]] = []
    for index, block in enumerate(blocks):
        # 每支队伍一组，组与组之间用空行隔开。
        if index:
            rows.append([None] * len(TEAM_EXPORT_HEADERS))
        rows.extend(block)
    return rows


class Exports:
    def __init__(self, catalog: Catalog, attendance: Attendance, settings: Settings) -> None:
        self.catalog, self.attendance, self.settings = catalog, attendance, settings

    def generate(self, kind: ExportKind, parameters: dict[str, str]) -> tuple[Path, str, int]:
        query_parameters = {
            key: value for key, value in parameters.items() if key not in {"page", "page_size"}
        }
        if kind == "battles":
            query = BattleQuery.model_validate(query_parameters)
            result = self.catalog.battles(query, limit=self.settings.export_limit)
        elif kind == "sieges":
            result = self.catalog.sieges(
                SiegeQuery.model_validate(query_parameters), limit=self.settings.export_limit
            )
        elif kind == "rankings":
            result = self.attendance.rankings(RankingQuery.model_validate(query_parameters))
            raise AppError("field_not_verified", result["reason"], status_code=422)
        elif kind == "player_teams":
            result = self.catalog.player_teams(
                PlayerTeamQuery.model_validate(query_parameters), limit=self.settings.export_limit
            )
        else:
            identifier = query_parameters.pop("siege_id", None)
            if identifier is None:
                raise AppError("invalid_request", "导出出勤必须提供 siege_id")
            identifier = TypeAdapter(InternalId).validate_python(identifier)
            detail = self.catalog.siege_detail(identifier)
            result = self.attendance.get(
                identifier, AttendanceQuery.model_validate(query_parameters)
            )
            result.update(
                items=result["members"],
                season={"id": detail["season_id"]},
                updated_at=datetime.now(UTC),
            )
        season_id = result["season"]["id"] if result.get("season") else None
        if season_id is None:
            raise AppError("season_state_conflict", "尚未创建可导出的当前赛季", status_code=409)
        if len(result["items"]) > self.settings.export_limit:
            raise AppError("export_limit_exceeded", "导出记录过多，请缩小筛选范围")
        # 文件生成与登记在同一个赛季写入锁内，避免清理遗漏导出。
        path: Path | None = None
        try:
            with self.catalog.db.transaction(serialized=True) as session:
                season = require(session, t.season, season_id)
                if season["status"] != "active":
                    raise AppError(
                        "cleanup_in_progress", "该赛季不允许创建导出文件", status_code=409
                    )
                directory = managed_path(self.settings.data_dir, "exports/" + str(season_id))
                directory.mkdir(parents=True, exist_ok=True)
                filename = f"stzb-{kind}-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid4().hex[:8]}.xlsx"
                path = directory / filename
                workbook = Workbook(write_only=True)
                sheet = workbook.create_sheet("数据")
                rows = result["items"]
                if kind == "player_teams":
                    season_seq = result["season"]["seq"] if result.get("season") else None
                    headers = TEAM_EXPORT_HEADERS
                    table_rows = team_export_rows(rows, season_seq)
                else:
                    columns = EXPORT_COLUMNS[kind]
                    headers = [header for header, _, _ in columns]
                    table_rows = [
                        [self._cell(row, key, transform) for _, key, transform in columns]
                        for row in rows
                    ]
                self._append(sheet, headers)
                for values in table_rows:
                    self._append(sheet, values)
                if not rows:
                    self._append(sheet, ["当前筛选范围没有已采集记录"])
                notes = workbook.create_sheet("统计说明")
                self._append(notes, ["项目", "内容"])
                for key, value in {
                    "赛季": season_id,
                    "筛选条件": {
                        FIELD_LABELS.get(name, name): value for name, value in parameters.items()
                    },
                    "生成时间": datetime.now(UTC),
                    "数据更新时间": result.get("updated_at"),
                    "名单来源": result.get("roster_snapshot_id", "不适用"),
                    "覆盖状态": result.get(
                        "coverage_status", result.get("event_coverage", "仅已采集数据")
                    ),
                    "未知说明": result.get("explanation", "空值表示无可靠数据；不得当作零"),
                    "字段验证": result.get(
                        "validation_status", "仅导出持久化字段，不代表协议已验收"
                    ),
                }.items():
                    self._append(notes, [key, value])
                try:
                    workbook.save(path)
                    inserted = session.connection().execute(
                        t.managed_artifact.insert().values(
                            season_id=int(season_id),
                            artifact_type="export",
                            file_path=str(path.relative_to(self.settings.data_dir.resolve())),
                            status="ready",
                            created_at=now(),
                            updated_at=now(),
                            expires_at=now(),
                        )
                    )
                    assert inserted.inserted_primary_key is not None
                    artifact_id = int(inserted.inserted_primary_key[0])
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
        except Exception:
            if path is not None:
                path.unlink(missing_ok=True)
            raise
        assert path is not None
        return path, filename, artifact_id

    @staticmethod
    def _cell(row: dict[str, Any], path: str, transform: ValueTransform | None) -> Any:
        value: Any = row
        for part in path.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(part)
        return transform(value) if transform is not None else value

    @staticmethod
    def _append(sheet: Any, values: list[Any]) -> None:
        cells = []
        for value in values:
            if isinstance(value, datetime):
                value = value.strftime("%Y-%m-%d %H:%M:%S")
            elif isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False, default=str)
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            cells.append(cell)
        sheet.append(cells)

    def release(self, path: Path, artifact_id: int) -> None:
        state = "deleted"
        try:
            managed_path(self.settings.data_dir, str(path)).unlink(missing_ok=True)
        except (OSError, AppError):
            state = "delete_failed"
            logger.error("export_delete_failed artifact_id=%s", artifact_id)
        with self.catalog.db.transaction(serialized=True) as session:
            session.execute(
                update(t.managed_artifact)
                .where(t.managed_artifact.c.id == artifact_id)
                .values(
                    status=state, deleted_at=now() if state == "deleted" else None, updated_at=now()
                )
            )

    def recover(self) -> None:
        # 服务重启后没有旧下载连接，清理由程序登记的过期临时导出。
        with self.catalog.db.transaction() as session:
            rows = list(
                session.execute(
                    select(t.managed_artifact).where(
                        t.managed_artifact.c.artifact_type == "export",
                        t.managed_artifact.c.status != "deleted",
                        t.managed_artifact.c.expires_at <= now(),
                    )
                ).mappings()
            )
        for row in rows:
            self.release(self.settings.data_dir / row["file_path"], row["id"])
