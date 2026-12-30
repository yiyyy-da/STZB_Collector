"""来源幂等、赛季隔离和不可变战报快照；提交后才发布通知。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any, Literal

from sqlalchemy import RowMapping, Table, func, select
from sqlalchemy.orm import Session

from stzb.core.errors import AppError
from stzb.core.events import EventBus
from stzb.domain.catalog import Catalog, build_lineup_facts, now, require, upsert_lineup_facts
from stzb.parser import PARSER_VERSION, BattleParseResult, SideSnapshot, parse_battle_messages
from stzb.protocol import DecodedFrame
from stzb.storage import tables as t
from stzb.storage.database import Database

Data = dict[str, Any]

# 协议 result 为进攻方视角枚举（2026-12-30 实战核对：1=攻胜 0=攻败 6=平局）；
# 其余取值语义未核对，只留 result_raw。与迁移 0012 的映射保持一致。
RESULT_CODES = {1: "attack_win", 0: "defend_win", 6: "draw"}


@dataclass(frozen=True, slots=True)
class IngestMessage:
    season_id: int
    capture_session_id: int
    direction: Literal["server_to_client", "client_to_server"]
    connection_key: str
    captured_at: datetime
    frame: DecodedFrame
    frame_no: int | None = None
    source_context_key: str | None = None
    raw_payload: bytes | None = None
    raw_retention_until: datetime | None = None
    identity_context_verified: bool = False


@dataclass(frozen=True, slots=True)
class IngestOutcome:
    source_message_id: str
    source_parse_status: str
    duplicate_source: bool
    battle_id: str | None
    battle_status: str | None
    warnings: tuple[str, ...] = ()
    battle_ids: tuple[str, ...] = ()


def _find(session: Session, table: Table, **where: Any) -> RowMapping | None:
    return (
        session.execute(
            select(table).where(*(table.c[key] == value for key, value in where.items()))
        )
        .mappings()
        .first()
    )


def _insert(session: Session, table: Table, values: Data) -> RowMapping:
    # 与赛季清理共用 MySQL 命名锁；唯一键仍是数据库层的最终保证。
    result = session.connection().execute(table.insert().values(**values))
    assert result.inserted_primary_key is not None
    return require(session, table, result.inserted_primary_key[0])


class BattleIngestor:
    def __init__(self, database: Database, events: EventBus) -> None:
        self.db, self.events = database, events

    def purge_expired(self) -> None:
        """只移除本项目表中已过期的原始消息；保留来源摘要和归一化事实。"""
        with self.db.transaction() as session:
            session.execute(
                t.source_message.update()
                .where(
                    t.source_message.c.raw_payload.is_not(None),
                    t.source_message.c.raw_retention_until <= now(),
                )
                .values(raw_payload=None)
            )

    def ingest(self, message: IngestMessage) -> IngestOutcome:
        self._validate(message)
        results = self._parse(message.frame)
        parse_status = self._status(message.frame, results)
        accepted = [result for result in results if result.status in {"parsed", "partial"}]
        warnings = tuple(
            dict.fromkeys(warning for result in results for warning in result.warnings)
        )
        captured = message.captured_at.astimezone(UTC).replace(tzinfo=None)
        digest = sha256(message.frame.frame_payload).digest()
        changed: dict[int, tuple[str, str]] = {}
        with self.db.transaction(serialized=True) as session:
            season = require(session, t.season, message.season_id)
            capture = require(session, t.capture_session, message.capture_session_id)
            if season["status"] != "active":
                raise AppError("season_state_conflict", "赛季当前不允许写入", status_code=409)
            if capture["season_id"] != message.season_id:
                raise AppError("data_conflict", "来源与赛季不一致", status_code=409)
            source = _find(
                session,
                t.source_message,
                capture_session_id=message.capture_session_id,
                direction=message.direction,
                payload_sha256=digest,
            )
            duplicate = source is not None
            if source is not None:
                if source["season_id"] != message.season_id:
                    raise AppError("data_conflict", "来源与赛季不一致", status_code=409)
                session.execute(
                    t.source_message.update()
                    .where(t.source_message.c.id == source["id"])
                    .values(
                        first_seen_at=min(captured, source["first_seen_at"]),
                        last_seen_at=max(captured, source["last_seen_at"]),
                        seen_count=func.least(t.source_message.c.seen_count + 1, 2**32 - 1),
                    )
                )
                # 重放不会延长原始载荷保留期，也不会用新上下文覆盖已有来源。
                parse_status = str(source["parse_status"])
                related = session.scalars(
                    select(t.battle_source_message.c.battle_id)
                    .where(t.battle_source_message.c.source_message_id == source["id"])
                    .distinct()
                    .order_by(t.battle_source_message.c.battle_id)
                ).all()
                for identifier in related:
                    battle_id = int(identifier)
                    battle = require(session, t.battle, battle_id)
                    if battle["season_id"] != message.season_id:
                        raise AppError("data_conflict", "战报与来源赛季不一致", status_code=409)
                    session.execute(
                        t.battle.update()
                        .where(t.battle.c.id == battle_id)
                        .values(
                            first_seen_at=min(captured, battle["first_seen_at"]),
                            last_seen_at=max(captured, battle["last_seen_at"]),
                            updated_at=now(),
                        )
                    )
                    changed[battle_id] = ("battle.updated", str(battle["configuration_status"]))
            else:
                retention = (
                    message.raw_retention_until.astimezone(UTC).replace(tzinfo=None)
                    if message.raw_retention_until is not None
                    else None
                )
                keep_raw = (
                    message.raw_payload is not None
                    and retention is not None
                    and retention > now()
                    and bool(accepted)
                )
                kinds = {result.message_kind for result in accepted}
                source = _insert(
                    session,
                    t.source_message,
                    {
                        "season_id": message.season_id,
                        "capture_session_id": message.capture_session_id,
                        "source_context_key": message.source_context_key,
                        "direction": message.direction,
                        "connection_key": message.connection_key,
                        "frame_no": message.frame_no,
                        "captured_at": captured,
                        "payload_sha256": digest,
                        "payload_length": len(message.frame.frame_payload),
                        "parse_status": parse_status,
                        "parser_version": PARSER_VERSION if results else None,
                        "message_type": (
                            f"battle_{next(iter(kinds))}"
                            if len(kinds) == 1
                            else "battle_batch"
                            if kinds
                            else None
                        ),
                        "raw_payload": message.raw_payload if keep_raw else None,
                        "raw_retention_until": retention if keep_raw else None,
                        "first_seen_at": captured,
                        "last_seen_at": captured,
                        "error_code": (
                            message.frame.error_code or (warnings[0] if warnings else None)
                        ),
                    },
                )
                for result in accepted:
                    battle_id, battle_status, created = self._save_result(
                        session, message, result, captured, int(source["id"])
                    )
                    previous = changed.get(battle_id)
                    event_name = (
                        "battle.created"
                        if created or previous and previous[0] == "battle.created"
                        else "battle.updated"
                    )
                    changed[battle_id] = (event_name, battle_status)
        # transaction 上下文已提交；异常回滚路径不会走到此处。
        for battle_id, (event_name, _) in changed.items():
            self.events.publish(event_name, str(battle_id), str(message.season_id))
        identifiers = tuple(str(identifier) for identifier in sorted(changed))
        return IngestOutcome(
            str(source["id"]),
            parse_status,
            duplicate,
            identifiers[0] if len(identifiers) == 1 else None,
            changed[int(identifiers[0])][1] if len(identifiers) == 1 else None,
            warnings,
            identifiers,
        )

    def _save_result(
        self,
        session: Session,
        message: IngestMessage,
        result: BattleParseResult,
        captured: datetime,
        source_id: int,
    ) -> tuple[int, str, bool]:
        battle, created, result_filled = self._battle(session, message, result, captured)
        battle_id = int(battle["id"])
        for relation in self._relations(result):
            if (
                _find(
                    session,
                    t.battle_source_message,
                    battle_id=battle_id,
                    source_message_id=source_id,
                    relation_type=relation,
                )
                is None
            ):
                session.execute(
                    t.battle_source_message.insert().values(
                        battle_id=battle_id,
                        source_message_id=source_id,
                        relation_type=relation,
                    )
                )
        summary = dict(battle["raw_summary_json"] or {})
        conflicts = list(summary.get("conflicts", []))
        self._snapshots(session, battle_id, result, source_id, conflicts)
        # result_filled：本次补填了此前未知的胜负（可能无阵容字段），需刷新阵容事实。
        if result.sides or result.side_info or result_filled:
            self._sync_player_teams(session, battle_id, message.season_id, captured)
        pending = list(summary.get("pending_stats", []))
        pending.extend(
            {**asdict(stat), "source_message_id": str(source_id)} for stat in result.stats
        )
        pending = self._statistics(session, battle_id, pending, conflicts)
        summary.update(
            fields={**summary.get("fields", {}), **result.raw_fields},
            pending_stats=pending,
            conflicts=conflicts[-32:],
        )
        status = "conflict" if conflicts else str(battle["configuration_status"])
        session.execute(
            t.battle.update()
            .where(t.battle.c.id == battle_id)
            .values(
                raw_summary_json=summary,
                configuration_status=status,
                updated_at=now(),
            )
        )
        return battle_id, status, created

    @staticmethod
    def _validate(message: IngestMessage) -> None:
        if not (
            0 < message.season_id < 2**64
            and 0 < message.capture_session_id < 2**64
            and message.direction in {"server_to_client", "client_to_server"}
            and 0 < len(message.connection_key) <= 191
            and len(message.source_context_key or "") <= 191
            and 0 < len(message.frame.frame_payload) <= 1024 * 1024
            and message.captured_at.tzinfo is not None
        ):
            raise AppError("invalid_request", "来源消息元数据无效")
        if message.raw_payload is not None and message.raw_payload != message.frame.frame_payload:
            raise AppError("invalid_request", "原始载荷与来源帧不一致")
        if message.raw_retention_until is not None and (
            message.raw_retention_until.tzinfo is None
            or message.raw_retention_until > datetime.now(UTC) + timedelta(days=1)
        ):
            raise AppError("invalid_request", "原始载荷保留期无效")
        if message.identity_context_verified and not message.source_context_key:
            raise AppError("invalid_request", "已验证身份范围缺少上下文")
        if message.frame_no is not None and not 0 < message.frame_no < 2**64:
            raise AppError("invalid_request", "来源帧编号无效")

    @staticmethod
    def _parse(frame: DecodedFrame) -> tuple[BattleParseResult, ...]:
        return parse_battle_messages(frame.json_value) if frame.decode_status == "decoded" else ()

    @staticmethod
    def _status(frame: DecodedFrame, results: tuple[BattleParseResult, ...]) -> str:
        if frame.decode_status == "error":
            return "error"
        if frame.decode_status == "unknown":
            return "ignored"
        statuses = {result.status for result in results}
        if statuses.intersection({"parsed", "partial"}):
            return "parsed" if statuses == {"parsed"} else "partial"
        if "error" in statuses:
            return "error"
        return "ignored" if statuses else "decoded"

    @staticmethod
    def _relations(result: BattleParseResult) -> list[str]:
        relations = []
        if result.configuration_present:
            relations.append("configuration")
        if result.detail_present:
            relations.append("detail")
        if result.stats:
            relations.append("stat")
        return relations

    def _battle(
        self,
        session: Session,
        message: IngestMessage,
        result: BattleParseResult,
        captured: datetime,
    ) -> tuple[RowMapping, bool, bool]:
        scope = (
            "verified:" + sha256((message.source_context_key or "").encode()).hexdigest()
            if message.identity_context_verified
            else f"capture:{message.capture_session_id}"
        )
        row = _find(
            session,
            t.battle,
            season_id=message.season_id,
            identity_scope_key=scope,
            battle_key=result.battle_key,
        )
        incoming = (
            "complete"
            if result.configuration_present and result.detail_present
            else "configuration_only"
            if result.configuration_present
            else "detail_only"
        )
        raw_result = result.raw_fields.get("result")
        result_code = (
            RESULT_CODES.get(raw_result, "unknown") if raw_result is not None else "unknown"
        )
        if row is None:
            return (
                _insert(
                    session,
                    t.battle,
                    {
                        "season_id": message.season_id,
                        "identity_scope_key": scope,
                        "battle_key": result.battle_key,
                        "source_context_key": message.source_context_key,
                        "identity_status": "verified"
                        if message.identity_context_verified
                        else "unknown",
                        "configuration_status": incoming,
                        "result_raw": raw_result,
                        "result_code": result_code,
                        "event_time_utc": None,
                        "first_seen_at": captured,
                        "last_seen_at": captured,
                    },
                ),
                True,
                result_code != "unknown",
            )
        current = str(row["configuration_status"])
        status = (
            "conflict"
            if current == "conflict"
            else "complete"
            if "complete" in {current, incoming} or current != incoming
            else current
        )
        values: Data = {
            "first_seen_at": min(captured, row["first_seen_at"]),
            "last_seen_at": max(captured, row["last_seen_at"]),
            "configuration_status": status,
        }
        # 胜负以首次观察为准；重复消息与补发不覆盖既有结论。
        result_filled = False
        if raw_result is not None and row["result_raw"] is None:
            result_filled = True
            values["result_raw"] = raw_result
            values["result_code"] = RESULT_CODES.get(raw_result, "unknown")
        session.execute(t.battle.update().where(t.battle.c.id == row["id"]).values(**values))
        return require(session, t.battle, row["id"]), False, result_filled

    @staticmethod
    def _conflict(
        conflicts: list[Data], source_id: int | str, field: str, old: Any, new: Any
    ) -> None:
        value = {
            "source_message_id": str(source_id),
            "field": field,
            "previous": old,
            "incoming": new,
        }
        if value not in conflicts:
            conflicts.append(value)
        if len(conflicts) > 32:
            del conflicts[:-32]

    def _identity(
        self,
        session: Session,
        side: RowMapping,
        identity: SideSnapshot,
        source_id: int,
        conflicts: list[Data],
    ) -> None:
        incoming = {
            "player_ref": identity.player_ref,
            "player_name": identity.player_name,
            "alliance_ref": identity.alliance_ref,
            "alliance_name": identity.alliance_name,
        }
        self._merge_values(session, t.battle_side, side, incoming, source_id, conflicts)
        # 探针始终记录本次观察（含冲突场景），便于人工核对；保留截图等已有标记。
        raw = dict(side["raw_fields"] or {})
        raw["_protocol_identity"] = {
            **incoming,
            "parser_version": PARSER_VERSION,
            "source_message_id": str(source_id),
        }
        session.execute(
            t.battle_side.update().where(t.battle_side.c.id == side["id"]).values(raw_fields=raw)
        )

    def _merge_values(
        self,
        session: Session,
        table: Table,
        row: RowMapping,
        incoming: Data,
        source_id: int | str,
        conflicts: list[Data],
    ) -> bool:
        changes: Data = {}
        conflict = False
        for key, value in incoming.items():
            if value is None:
                continue
            if row[key] is None:
                changes[key] = value
            elif row[key] != value:
                conflict = True
                self._conflict(conflicts, source_id, f"{table.name}.{key}", row[key], value)
        if changes and not conflict:
            session.execute(table.update().where(table.c.id == row["id"]).values(**changes))
        return conflict

    def _snapshots(
        self,
        session: Session,
        battle_id: int,
        result: BattleParseResult,
        source_id: int,
        conflicts: list[Data],
    ) -> None:
        for side_code in set(result.sides) | set(result.side_info):
            heroes = result.sides.get(side_code, ())
            identity = result.side_info.get(side_code)
            if not heroes and identity is None:
                continue
            side = _find(session, t.battle_side, battle_id=battle_id, side_code=side_code)
            if side is None:
                side = _insert(
                    session, t.battle_side, {"battle_id": battle_id, "side_code": side_code}
                )
            if identity is not None:
                self._identity(session, side, identity, source_id, conflicts)
            for hero in heroes:
                hero_row = _find(
                    session, t.battle_hero, battle_side_id=side["id"], position_no=hero.position_no
                )
                values = {
                    "original_index": hero.original_index,
                    "hero_ref": hero.hero_ref,
                    "hero_level": hero.hero_level,
                    "troop_code": hero.troop_code,
                    "redness": hero.redness,
                    "treasure_ref": hero.treasure_ref,
                }
                if hero_row is None:
                    hero_row = _insert(
                        session,
                        t.battle_hero,
                        {
                            "battle_side_id": side["id"],
                            "position_no": hero.position_no,
                            **values,
                            "position_status": hero.position_status,
                            "raw_fields": hero.raw_fields,
                        },
                    )
                elif self._merge_values(
                    session, t.battle_hero, hero_row, values, source_id, conflicts
                ):
                    # 身份/等级冲突时不把新战法写到旧武将下。
                    continue
                for skill in hero.skills:
                    row = _find(
                        session,
                        t.battle_skill,
                        battle_hero_id=hero_row["id"],
                        slot_no=skill.slot_no,
                    )
                    skill_values = {"skill_ref": skill.skill_ref, "skill_level": skill.skill_level}
                    if row is None:
                        _insert(
                            session,
                            t.battle_skill,
                            {
                                "battle_hero_id": hero_row["id"],
                                "slot_no": skill.slot_no,
                                **skill_values,
                                "slot_status": skill.slot_status,
                                "raw_fields": skill.raw_fields,
                            },
                        )
                    elif (
                        not self._merge_values(
                            session, t.battle_skill, row, skill_values, source_id, conflicts
                        )
                        and skill.slot_status == "configured"
                    ):
                        session.execute(
                            t.battle_skill.update()
                            .where(t.battle_skill.c.id == row["id"])
                            .values(slot_status="configured")
                        )

    @staticmethod
    def _record_participation(session: Session, battle_id: int, team_id: int, side_id: int) -> None:
        # 复合主键事实表：幂等插入，无自增主键可回读。
        if (
            _find(
                session,
                t.battle_team_participation,
                battle_id=battle_id,
                player_team_id=team_id,
            )
            is None
        ):
            session.execute(
                t.battle_team_participation.insert().values(
                    {"battle_id": battle_id, "player_team_id": team_id, "battle_side_id": side_id}
                )
            )

    def _sync_player_teams(
        self, session: Session, battle_id: int, season_id: int, captured: datetime
    ) -> None:
        """把满槽主力阵容按 玩家+队伍签名 去重写入队伍库；战法变化签名不同，自动成新版本。"""
        sides = list(
            session.execute(
                select(t.battle_side, t.battle.c.battle_key, t.battle.c.last_seen_at)
                .join(t.battle, t.battle_side.c.battle_id == t.battle.c.id)
                .where(t.battle_side.c.battle_id == battle_id)
            ).mappings()
        )
        items = Catalog.battle_side_team_items(session, sides)
        # 土地/城池守军等 NPC 战报整场排除：要求双方 side 均已命名。
        if sum(item["player_name"] is not None for item in items) < 2:
            return
        # 胜负统计只记主力对主力：任一方非满槽（如驻防小队）则整场不计参战。
        decisive = len(items) >= 2 and all(Catalog.is_full_lineup(item["heroes"]) for item in items)
        battle_seen = max(side["last_seen_at"] for side in sides)
        for item in items:
            if item["player_name"] is None or not Catalog.is_full_lineup(item["heroes"]):
                continue
            player_ref = item["_player_ref"]
            identity_key = f"ref:{player_ref}" if player_ref else f"name:{item['player_name']}"
            digest = Catalog.team_signature_hash(item["heroes"])
            row = _find(
                session,
                t.player_team,
                season_id=season_id,
                identity_key=identity_key,
                signature_hash=digest,
            )
            if row is None:
                team_row = _insert(
                    session,
                    t.player_team,
                    {
                        "season_id": season_id,
                        "identity_key": identity_key,
                        "player_ref": player_ref,
                        "player_name": item["player_name"],
                        "alliance_name": item["alliance_name"],
                        "signature_hash": digest,
                        "heroes": item["heroes"],
                        "battle_id": battle_id,
                        "first_seen_at": captured,
                        "last_seen_at": battle_seen,
                    },
                )
            else:
                team_row = row
                values: Data = {
                    # 队伍的观察时间跟随来源战报时间，而非本条消息的入库时刻。
                    "last_seen_at": max(battle_seen, row["last_seen_at"]),
                    "player_ref": player_ref or row["player_ref"],
                    "player_name": item["player_name"],
                    "alliance_name": item["alliance_name"] or row["alliance_name"],
                }
                # 仅当来源战报不早于已记录的来源战报时，才切换指针并刷新阵容快照。
                recorded_seen = (
                    session.scalar(
                        select(t.battle.c.last_seen_at).where(t.battle.c.id == row["battle_id"])
                    )
                    if row["battle_id"] is not None
                    else None
                )
                if recorded_seen is None or battle_seen >= recorded_seen:
                    values["battle_id"] = battle_id
                    values["heroes"] = item["heroes"]
                session.execute(
                    t.player_team.update().where(t.player_team.c.id == row["id"]).values(**values)
                )
            if decisive:
                self._record_participation(
                    session, battle_id, int(team_row["id"]), int(item["_id"])
                )
        if decisive:
            self._record_lineup_facts(session, battle_id, season_id, sides, battle_seen, items)

    def _record_lineup_facts(
        self,
        session: Session,
        battle_id: int,
        season_id: int,
        sides: list[RowMapping],
        battle_seen: datetime,
        items: list[Data],
    ) -> None:
        """阵容胜率累计事实：全局表无赛季外键，赛季数据清除后统计保留。"""
        season_seq = session.scalar(select(t.season.c.seq).where(t.season.c.id == season_id))
        result_code = session.scalar(
            select(t.battle.c.result_code).where(t.battle.c.id == battle_id)
        )
        battle_key = str(sides[0]["battle_key"]) if sides else None
        if season_seq is None or result_code is None or battle_key is None:
            return
        built = build_lineup_facts(
            int(season_seq), battle_key, str(result_code), battle_seen, items
        )
        if built is not None:
            upsert_lineup_facts(session, *built)

    def _statistics(
        self, session: Session, battle_id: int, pending: list[Data], conflicts: list[Data]
    ) -> list[Data]:
        unresolved: list[Data] = []
        for stat in pending:
            # 单独的 report 不证明武将位置；仅在当前快照中战法归属唯一时关联。
            candidates = list(
                session.execute(
                    select(t.battle_skill.c.battle_hero_id, t.battle_skill.c.slot_no)
                    .join(t.battle_hero, t.battle_hero.c.id == t.battle_skill.c.battle_hero_id)
                    .join(t.battle_side, t.battle_side.c.id == t.battle_hero.c.battle_side_id)
                    .where(
                        t.battle_side.c.battle_id == battle_id,
                        t.battle_skill.c.skill_ref == stat["skill_ref"],
                        t.battle_skill.c.slot_status == "configured",
                    )
                ).mappings()
            )
            if len(candidates) != 1 or conflicts:
                if len(unresolved) < 64:
                    unresolved.append(stat)
                else:
                    self._conflict(
                        conflicts,
                        stat["source_message_id"],
                        "pending_stats_limit",
                        64,
                        len(pending),
                    )
                continue
            target = candidates[0]
            values = {
                key: stat[key] for key in ("activation_count", "damage_amount", "rescue_amount")
            }
            row = _find(
                session,
                t.battle_stat,
                battle_hero_id=target["battle_hero_id"],
                stat_key=stat["stat_key"],
            )
            if row is None:
                _insert(
                    session,
                    t.battle_stat,
                    {
                        "battle_hero_id": target["battle_hero_id"],
                        "stat_key": stat["stat_key"],
                        "skill_ref": stat["skill_ref"],
                        "skill_slot_no": target["slot_no"],
                        **values,
                        "stat_status": stat["stat_status"],
                        "raw_fragment": stat["raw_fragment"],
                    },
                )
            elif not self._merge_values(
                session, t.battle_stat, row, values, stat["source_message_id"], conflicts
            ):
                merged = {
                    key: row[key] if row[key] is not None else value
                    for key, value in values.items()
                }
                session.execute(
                    t.battle_stat.update()
                    .where(t.battle_stat.c.id == row["id"])
                    .values(
                        stat_status="verified"
                        if all(v is not None for v in merged.values())
                        else "partial"
                    )
                )
        return unresolved


__all__ = ["BattleIngestor", "IngestMessage", "IngestOutcome"]
