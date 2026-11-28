"""按查询结果生成受管 XLSX，文本始终以字符串单元格写入。"""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from pydantic import TypeAdapter
from sqlalchemy import select, update

from stzb.api.inputs import AttendanceQuery, BattleQuery, InternalId, RankingQuery, SiegeQuery
from stzb.core.config import Settings
from stzb.core.errors import AppError
from stzb.core.files import managed_path
from stzb.domain.attendance import Attendance
from stzb.domain.catalog import Catalog, now, require
from stzb.storage import tables as t

ExportKind = Literal["battles", "sieges", "attendance", "rankings"]
logger = logging.getLogger(__name__)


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
                headers = list(rows[0]) if rows else ["说明"]
                self._append(sheet, headers)
                for row in rows:
                    self._append(sheet, [row.get(key) for key in headers])
                if not rows:
                    self._append(sheet, ["当前筛选范围没有已采集记录"])
                notes = workbook.create_sheet("统计说明")
                self._append(notes, ["项目", "内容"])
                for key, value in {
                    "赛季": season_id,
                    "筛选条件": parameters,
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
    def _append(sheet: Any, values: list[Any]) -> None:
        cells = []
        for value in values:
            if isinstance(value, datetime):
                value = value.isoformat()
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
