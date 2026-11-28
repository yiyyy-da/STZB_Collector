"""赛季写入隔离与可恢复清理。业务表和文件均成功后才标记完成。"""

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from uuid import uuid4

from sqlalchemy import delete, func, select, true

from stzb.api.inputs import SeasonCreate
from stzb.core.errors import AppError
from stzb.core.events import EventBus
from stzb.core.files import managed_path
from stzb.domain.catalog import Data, now, require, season_public
from stzb.storage import tables as t
from stzb.storage.database import Database

logger = logging.getLogger(__name__)


class Seasons:
    def __init__(self, db: Database, events: EventBus, data_dir: Path) -> None:
        self.db = db
        self.events = events
        self.data_dir = data_dir
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="season-cleanup")
        self._jobs: dict[str, Future[None]] = {}
        self._lock = Lock()
        self._retry: set[str] = set()
        self._shutting_down = False

    def list(self) -> Data:
        with self.db.transaction() as session:
            rows = (
                session.execute(
                    select(t.season).order_by(t.season.c.seq.desc(), t.season.c.id.desc())
                )
                .mappings()
                .all()
            )
        return {"items": [season_public(row) for row in rows]}

    def select(self, identifier: str) -> Data:
        with self.db.transaction(serialized=True) as session:
            row = require(session, t.season, identifier)
            if row["status"] != "active":
                raise AppError(
                    "season_state_conflict", "仅进行中的赛季可设为当前赛季", status_code=409
                )
            running = session.scalar(
                select(func.count())
                .select_from(t.capture_session)
                .where(t.capture_session.c.status.in_(["starting", "running"]))
            )
            if running:
                raise AppError(
                    "capture_already_running", "采集运行中，禁止切换当前赛季", status_code=409
                )
            session.execute(
                t.season.update()
                .where(t.season.c.is_current == true())
                .values(is_current=False, updated_at=now())
            )
            session.execute(
                t.season.update()
                .where(t.season.c.id == int(identifier))
                .values(is_current=True, updated_at=now())
            )
            result = season_public(require(session, t.season, identifier))
        self.events.publish("season.changed", identifier, identifier)
        return result

    def create(self, data: SeasonCreate) -> Data:
        with self.db.transaction(serialized=True) as session:
            keys = data.model_dump()
            # 仅非空标识参与查重；留空表示未知，不做身份约束。
            conditions = [t.season.c.status != "closed"]
            for key in ("server_key", "season_key"):
                if keys[key] is not None:
                    conditions.append(t.season.c[key] == keys[key])
            conflict = (
                session.scalar(select(t.season.c.id).where(*conditions))
                if len(conditions) > 1
                else None
            )
            if conflict is not None:
                raise AppError("season_key_conflict", "同标识赛季尚未结束清理", status_code=409)
            seq = int(session.scalar(select(func.max(t.season.c.seq))) or 0) + 1
            has_current = (
                session.scalar(
                    select(t.season.c.id).where(t.season.c.is_current == true()).limit(1)
                )
                is not None
            )
            result = session.connection().execute(
                t.season.insert().values(
                    **keys,
                    status="active",
                    seq=seq,
                    is_current=not has_current,
                    created_at=now(),
                    updated_at=now(),
                )
            )
            assert result.inserted_primary_key is not None
            created = season_public(require(session, t.season, result.inserted_primary_key[0]))
        if created["is_current"]:
            self.events.publish("season.changed", created["id"], created["id"])
        return created

    def begin_close(self, identifier: str) -> Data:
        with self.db.transaction(serialized=True) as session:
            row = require(session, t.season, identifier)
            if row["status"] == "closed":
                raise AppError("season_state_conflict", "该赛季已清理完成", status_code=409)
            context = dict(row["context_json"] or {})
            cleanup = dict(context.get("_cleanup", {}))
            counts = {
                key: int(
                    session.scalar(
                        select(func.count())
                        .select_from(table)
                        .where(table.c.season_id == int(identifier))
                    )
                    or 0
                )
                for key, table in (
                    ("battles", t.battle),
                    ("source_messages", t.source_message),
                    ("siege_events", t.siege_event),
                    ("team_observations", t.team_observation),
                    ("player_teams", t.player_team),
                    ("artifacts", t.managed_artifact),
                )
            }
            cleanup.update(
                task_id=cleanup.get("task_id", "cleanup-" + uuid4().hex),
                status="closing",
                failed_artifact_ids=[],
                error_code=None,
                counts=counts,
            )
            context["_cleanup"] = cleanup
            session.execute(
                t.season.update()
                .where(t.season.c.id == int(identifier))
                .values(status="closing", closed_at=now(), updated_at=now(), context_json=context)
            )
        self.events.publish("season.cleanup", identifier, identifier)
        return {
            "season_id": identifier,
            "status": "closing",
            "cleanup_task_id": cleanup["task_id"],
            "estimated_counts": counts,
        }

    def preview_close(self, identifier: str) -> Data:
        """只读预览；采集继续时数量可能变化，实际清理由事务重新统计。"""
        with self.db.transaction() as session:
            row = require(session, t.season, identifier)
            counts = {
                key: int(
                    session.scalar(
                        select(func.count())
                        .select_from(table)
                        .where(table.c.season_id == int(identifier))
                    )
                    or 0
                )
                for key, table in (
                    ("battles", t.battle),
                    ("source_messages", t.source_message),
                    ("siege_events", t.siege_event),
                    ("artifacts", t.managed_artifact),
                    ("capture_sessions", t.capture_session),
                    ("roster_snapshots", t.roster_snapshot),
                    ("team_observations", t.team_observation),
                    ("player_teams", t.player_team),
                )
            }
            return {"season_id": identifier, "status": row["status"], "estimated_counts": counts}

    def schedule(self, identifier: str) -> None:
        with self._lock:
            if self._shutting_down:
                return
            job = self._jobs.get(identifier)
            if job is not None and not job.done():
                self._retry.add(identifier)
                return
            job = self._executor.submit(self._cleanup, identifier)
            self._jobs[identifier] = job
        # 放在锁外注册：任务可能已经完成，回调会立即在当前线程执行。
        job.add_done_callback(lambda _: self._finished(identifier, job))

    def _finished(self, identifier: str, completed: Future[None]) -> None:
        with self._lock:
            if self._jobs.get(identifier) is not completed:
                return
            self._jobs.pop(identifier, None)
            retry = identifier in self._retry
            self._retry.discard(identifier)
        if retry:
            self.schedule(identifier)

    def recover(self) -> None:
        with self.db.transaction(serialized=True) as session:
            # 重启后不恢复旧进程，只修正本项目持久化的未结束会话。
            session.execute(
                t.capture_session.update()
                .where(t.capture_session.c.status.in_(["starting", "running"]))
                .values(status="error", ended_at=now(), error_code="service_restarted")
            )
            rows = (
                session.execute(select(t.season.c.id).where(t.season.c.status == "closing"))
                .scalars()
                .all()
            )
        for identifier in rows:
            self.schedule(str(identifier))

    def _cleanup(self, identifier: str) -> None:
        try:
            self.clean(identifier)
        except Exception as exc:
            logger.error(
                "cleanup_failed season_id=%s exception_type=%s", identifier, type(exc).__name__
            )
            try:
                with self.db.transaction(serialized=True) as session:
                    row = require(session, t.season, identifier)
                    context = dict(row["context_json"] or {})
                    cleanup = dict(context.get("_cleanup", {}))
                    cleanup.update(status="cleanup_failed", error_code="cleanup_failed")
                    context["_cleanup"] = cleanup
                    session.execute(
                        t.season.update()
                        .where(t.season.c.id == int(identifier))
                        .values(status="cleanup_failed", updated_at=now(), context_json=context)
                    )
            except Exception as failure:
                logger.error(
                    "cleanup_failure_record_unavailable exception_type=%s", type(failure).__name__
                )
            self.events.publish("season.cleanup", identifier, identifier)

    def clean(self, identifier: str) -> None:
        with self.db.transaction(serialized=True) as session:
            row = require(session, t.season, identifier)
            if row["status"] != "closing":
                return
            active = session.scalar(
                select(func.count())
                .select_from(t.capture_session)
                .where(
                    t.capture_session.c.season_id == int(identifier),
                    t.capture_session.c.status.in_(["starting", "running"]),
                )
            )
            if active:
                raise AppError("capture_still_running", "采集进程尚未停止", status_code=409)
            artifacts = list(
                session.execute(
                    select(t.managed_artifact).where(
                        t.managed_artifact.c.season_id == int(identifier)
                    )
                ).mappings()
            )
        failed = []
        for artifact in artifacts:
            try:
                path = managed_path(self.data_dir, artifact["file_path"])
                if path.exists() and not path.is_file():
                    raise OSError("not a managed file")
                path.unlink(missing_ok=True)
                state = "deleted"
            except (OSError, AppError):
                failed.append(str(artifact["id"]))
                state = "delete_failed"
            with self.db.transaction(serialized=True) as session:
                session.execute(
                    t.managed_artifact.update()
                    .where(t.managed_artifact.c.id == artifact["id"])
                    .values(
                        status=state,
                        deleted_at=now() if state == "deleted" else None,
                        updated_at=now(),
                    )
                )
        fallback = None
        with self.db.transaction(serialized=True) as session:
            row = require(session, t.season, identifier)
            context = dict(row["context_json"] or {})
            cleanup = dict(context.get("_cleanup", {}))
            cleanup.update(
                failed_artifact_ids=failed,
                status="cleanup_failed" if failed else "closed",
                error_code="artifact_delete_failed" if failed else None,
            )
            if failed:
                context["_cleanup"] = cleanup
                session.execute(
                    t.season.update()
                    .where(t.season.c.id == int(identifier))
                    .values(status="cleanup_failed", context_json=context, updated_at=now())
                )
            else:
                for table in (
                    t.battle,
                    t.team_observation,
                    t.player_team,
                    t.siege_event,
                    t.roster_snapshot,
                    t.source_message,
                    t.capture_session,
                    t.managed_artifact,
                ):
                    session.execute(delete(table).where(table.c.season_id == int(identifier)))
                session.execute(
                    t.season.update()
                    .where(t.season.c.id == int(identifier))
                    .values(
                        status="closed",
                        is_current=False,
                        cleanup_completed_at=now(),
                        context_json={"_cleanup": cleanup},
                        updated_at=now(),
                    )
                )
                fallback = None
                if row["is_current"]:
                    fallback = session.scalar(
                        select(t.season.c.id)
                        .where(t.season.c.status == "active", t.season.c.id != int(identifier))
                        .order_by(t.season.c.id.desc())
                        .limit(1)
                    )
                    if fallback is not None:
                        session.execute(
                            t.season.update()
                            .where(t.season.c.id == fallback)
                            .values(is_current=True, updated_at=now())
                        )
        self.events.publish("season.cleanup", identifier, identifier)
        if fallback is not None:
            self.events.publish("season.changed", str(fallback), str(fallback))

    def shutdown(self) -> None:
        with self._lock:
            self._shutting_down = True
        self._executor.shutdown(wait=True)
