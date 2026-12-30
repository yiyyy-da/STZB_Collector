"""持久化查询与资料维护；不在 API 路由内拼接 SQL。"""

import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from sqlalchemy import RowMapping, Select, case, distinct, func, select, true
from sqlalchemy.orm import Session

from stzb.api.inputs import (
    BattleQuery,
    LineupStatsQuery,
    PlayerTeamQuery,
    ReferenceCreate,
    ReferenceImport,
    ReferenceQuery,
    ReferenceUpdate,
    SiegeQuery,
    db_time,
)
from stzb.core.errors import AppError
from stzb.storage import tables as t
from stzb.storage.database import Database

Data = dict[str, Any]

# 出战兵种编码表（2026-11-29 定）：*_hero_type 逐槽编码，抓包 32 样本同玩家同武将零冲突；
# 12=重步兵/22=长枪兵由用户（敕丨山虎）在游戏内核对沮授定序，172=白衣死士由用户核对
# 司马懿定名（官网 2023 快照无该二阶兵种）。新码出现时补表；未知码回退字典基础兵种。
# 单数字码 1/2/3=基础兵种（2026-11-30 全库按 ref 共现验证：1 只配 11/21、2 只配 12/22、
# 3 只配 13/23，106 ref 仅 5 个跨类位）；33/42/43/103/173 待用户在游戏内核对后补。
TROOP_CODE_NAMES = {
    "1": "弓兵",
    "2": "步兵",
    "3": "骑兵",
    "11": "长弓兵",
    "12": "重步兵",
    "13": "重骑兵",
    "21": "弩兵",
    "22": "长枪兵",
    "23": "轻骑兵",
    "31": "死士",
    "32": "禁卫",
    "52": "蛮兵",
    "53": "象兵",
    "153": "铁骑兵",
    "172": "白衣死士",
}


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def public(row: RowMapping, *, omit: set[str] | None = None) -> Data:
    result: Data = {}
    for key, value in row.items():
        if key in (omit or set()):
            continue
        if key == "id" or key.endswith("_id"):
            value = str(value) if value is not None else None
        elif isinstance(value, datetime):
            value = value.replace(tzinfo=UTC)
        elif isinstance(value, bytes):
            value = value.hex()
        result[key] = value
    return result


def require(session: Session, table: Any, identifier: str | int) -> RowMapping:
    row = session.execute(select(table).where(table.c.id == int(identifier))).mappings().first()
    if row is None:
        raise AppError("not_found", "资源不存在", status_code=404)
    return row


def current_season(session: Session) -> RowMapping | None:
    return (
        session.execute(select(t.season).where(t.season.c.is_current == true())).mappings().first()
    )


def season_context(session: Session, identifier: str | None) -> RowMapping | None:
    return require(session, t.season, identifier) if identifier else current_season(session)


def season_public(row: RowMapping) -> Data:
    result = public(row, omit={"context_json"})
    context = row["context_json"] or {}
    result["context_json"] = {
        key: value for key, value in context.items() if not key.startswith("_")
    }
    if "_cleanup" in context:
        result["cleanup"] = context["_cleanup"]
    return result


def page_result(
    items: list[Data],
    total: int,
    page: int,
    page_size: int,
    season: RowMapping | None = None,
) -> Data:
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "updated_at": datetime.now(UTC),
        "season": season_public(season) if season is not None else None,
    }


def paginate(
    session: Session, statement: Select[Any], page: int, page_size: int, limit: int | None = None
) -> tuple[list[RowMapping], int]:
    total = int(
        session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    )
    if limit is not None:
        if total > limit:
            raise AppError("export_limit_exceeded", "导出记录过多，请缩小筛选范围", status_code=400)
        statement = statement.limit(limit)
    else:
        statement = statement.offset((page - 1) * page_size).limit(page_size)
    return list(session.execute(statement).mappings()), total


# ── 阵容胜率统计（跨赛季累计）────────────────────────────────────────────
# 分组键只含武将+站位与战法 ref；红度/宝物/等级/兵种不参与分组。
# 事实表 lineup_battle_record 无 season/battle 外键，赛季数据清除后统计保留；
# 组键取战斗时刻快照（battle_side/battle_hero/battle_skill），不受队伍库快照刷新影响。


def lineup_team_key(heroes: list[Data]) -> tuple[tuple[int, str], ...]:
    return tuple(
        sorted(
            (int(hero["position_no"]), str(hero["hero_ref"] or hero.get("hero_name") or ""))
            for hero in heroes
        )
    )


def lineup_version_key(heroes: list[Data]) -> tuple[Any, ...]:
    skills = tuple(
        sorted(
            (int(hero["position_no"]), int(skill["slot_no"]), str(skill["skill_ref"] or ""))
            for hero in heroes
            for skill in hero.get("skills", [])
        )
    )
    return (*lineup_team_key(heroes), skills)


def lineup_signature(key: tuple[Any, ...]) -> str:
    payload = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_lineup_facts(
    season_seq: int,
    battle_key: str,
    result_code: str,
    observed_at: datetime,
    items: list[Data],
) -> tuple[list[Data], list[Data]] | None:
    """由战斗时刻阵容构造参战事实与组合字典行；口径与队伍库 decisive 一致。"""
    # 土地/城池守军等 NPC 战报整场排除：要求双方 side 均已命名。
    if sum(item["player_name"] is not None for item in items) < 2:
        return None
    # 只记主力对主力：任一方非满槽（如驻防小队）则整场不计。
    if len(items) < 2 or not all(Catalog.is_full_lineup(item["heroes"]) for item in items):
        return None
    facts: list[Data] = []
    groups: list[Data] = []
    seen_groups: set[str] = set()
    for item in items:
        if item["player_name"] is None:
            continue
        heroes_json = [
            {
                "position_no": hero["position_no"],
                "hero_ref": hero["hero_ref"],
                "hero_name": hero.get("hero_name"),
            }
            for hero in sorted(item["heroes"], key=lambda hero: hero["position_no"])
        ]
        skills_json = [
            {
                "position_no": hero["position_no"],
                "slot_no": skill["slot_no"],
                "skill_ref": skill["skill_ref"],
            }
            for hero in sorted(item["heroes"], key=lambda hero: hero["position_no"])
            for skill in sorted(hero["skills"], key=lambda skill: skill["slot_no"])
        ]
        team_signature = lineup_signature(lineup_team_key(item["heroes"]))
        version_signature = lineup_signature(lineup_version_key(item["heroes"]))
        facts.append(
            {
                "season_seq": season_seq,
                "battle_key": str(battle_key),
                "side_code": item["side_code"],
                "team_signature": team_signature,
                "version_signature": version_signature,
                "result_code": Catalog._team_result(item["side_code"], result_code),
                "player_ref": item["_player_ref"],
                "player_name": item["player_name"],
                "first_seen_at": observed_at,
                "last_seen_at": observed_at,
            }
        )
        for group in (
            {
                "signature": team_signature,
                "kind": "team",
                "heroes_json": heroes_json,
                "skills_json": None,
                "first_seen_at": observed_at,
                "last_seen_at": observed_at,
            },
            {
                "signature": version_signature,
                "kind": "version",
                "heroes_json": heroes_json,
                "skills_json": skills_json,
                "first_seen_at": observed_at,
                "last_seen_at": observed_at,
            },
        ):
            if str(group["signature"]) not in seen_groups:
                seen_groups.add(str(group["signature"]))
                groups.append(group)
    return facts, groups


def upsert_lineup_facts(session: Session, facts: list[Data], groups: list[Data]) -> None:
    for group in groups:
        row = (
            session.execute(
                select(t.lineup_group).where(t.lineup_group.c.signature == group["signature"])
            )
            .mappings()
            .first()
        )
        if row is None:
            session.execute(t.lineup_group.insert().values(**group))
        else:
            session.execute(
                t.lineup_group.update()
                .where(t.lineup_group.c.signature == group["signature"])
                .values(last_seen_at=max(group["last_seen_at"], row["last_seen_at"]))
            )
    for fact in facts:
        row = (
            session.execute(
                select(t.lineup_battle_record).where(
                    t.lineup_battle_record.c.season_seq == fact["season_seq"],
                    t.lineup_battle_record.c.battle_key == fact["battle_key"],
                    t.lineup_battle_record.c.side_code == fact["side_code"],
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            session.execute(t.lineup_battle_record.insert().values(**fact))
            continue
        values: Data = {
            "last_seen_at": max(fact["last_seen_at"], row["last_seen_at"]),
            "player_ref": fact["player_ref"] or row["player_ref"],
            "player_name": fact["player_name"],
        }
        # 首个已知胜负为准：仅 unknown 可被补填为已知，与 battle.result_code 的补填时序一致。
        if row["result_code"] == "unknown" and fact["result_code"] != "unknown":
            values["result_code"] = fact["result_code"]
        session.execute(
            t.lineup_battle_record.update()
            .where(
                t.lineup_battle_record.c.season_seq == fact["season_seq"],
                t.lineup_battle_record.c.battle_key == fact["battle_key"],
                t.lineup_battle_record.c.side_code == fact["side_code"],
            )
            .values(**values)
        )


def _lineup_skill_views(skills_json: list[Data], skill_names: dict[str, str]) -> list[Data]:
    views: list[Data] = []
    for skill in sorted(
        skills_json, key=lambda item: (int(item["position_no"]), int(item["slot_no"]))
    ):
        skill_ref = str(skill["skill_ref"]) if skill.get("skill_ref") else None
        views.append(
            {
                "slot_no": int(skill["slot_no"]),
                "skill_ref": skill_ref,
                "skill_name": skill_names.get(skill_ref) if skill_ref else None,
                "skill_level": None,
                "slot_status": "configured",
            }
        )
    return views


def _lineup_hero_views(
    heroes_json: list[Data],
    hero_names: dict[str, str],
    skills_json: list[Data] | None = None,
    skill_names: dict[str, str] | None = None,
) -> list[Data]:
    by_position: dict[int, list[Data]] = {}
    for skill in skills_json or []:
        by_position.setdefault(int(skill["position_no"]), []).append(skill)
    views: list[Data] = []
    for hero in sorted(heroes_json, key=lambda hero: int(hero["position_no"])):
        hero_ref = str(hero["hero_ref"]) if hero.get("hero_ref") else None
        position = int(hero["position_no"])
        views.append(
            {
                "position_no": position,
                "position_status": None,
                "hero_ref": hero_ref,
                "hero_name": (hero_names.get(hero_ref) if hero_ref else None)
                or hero.get("hero_name"),
                "hero_level": None,
                "troop_code": None,
                "redness": None,
                "troop_type": None,
                "troop_type_source": None,
                "treasure_ref": None,
                "treasure_name": None,
                "skills": (
                    _lineup_skill_views(by_position.get(position, []), skill_names or {})
                    if skills_json is not None
                    else []
                ),
            }
        )
    return views


def _lineup_battle_stats(row: RowMapping) -> Data:
    battles = int(row["battles"])
    wins = int(row["wins"] or 0)
    losses = int(row["losses"] or 0)
    draws = int(row["draws"] or 0)
    return {
        "battles": battles,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "win_rate": round(wins / battles, 4) if battles else None,
        "draw_rate": round(draws / battles, 4) if battles else None,
    }


class Catalog:
    def __init__(self, database: Database) -> None:
        self.db = database

    def current(self) -> Data:
        with self.db.transaction() as session:
            row = current_season(session)
            return {"season": season_public(row) if row else None}

    def references(self, query: ReferenceQuery, *, limit: int | None = None) -> Data:
        statement = select(t.reference_data)
        for key in ("reference_type", "external_id", "status"):
            value = getattr(query, key)
            if value is not None:
                statement = statement.where(t.reference_data.c[key] == value)
        if query.display_name:
            statement = statement.where(
                t.reference_data.c.display_name.like(f"%{query.display_name}%")
            )
        with self.db.transaction() as session:
            rows, total = paginate(
                session,
                statement.order_by(t.reference_data.c.id.desc()),
                query.page,
                query.page_size,
                limit,
            )
            return page_result([public(row) for row in rows], total, query.page, query.page_size)

    def create_reference(self, data: ReferenceCreate) -> Data:
        with self.db.transaction(serialized=True) as session:
            values = data.model_dump()
            values.update(created_at=now(), updated_at=now())
            result = session.connection().execute(t.reference_data.insert().values(**values))
            assert result.inserted_primary_key is not None
            return public(require(session, t.reference_data, result.inserted_primary_key[0]))

    def update_reference(self, identifier: str, data: ReferenceUpdate) -> Data:
        with self.db.transaction(serialized=True) as session:
            old = require(session, t.reference_data, identifier)
            changes = data.model_dump(exclude_unset=True)
            changes["updated_at"] = now()
            if changes.get("source_version", old["source_version"]) != old["source_version"]:
                # 来源版本变更新增版本，保留旧版本的名称和来源。
                values = {
                    key: value for key, value in old.items() if key not in {"id", "created_at"}
                }
                values.update(changes, created_at=now())
                result = session.connection().execute(t.reference_data.insert().values(**values))
                assert result.inserted_primary_key is not None
                return public(require(session, t.reference_data, result.inserted_primary_key[0]))
            metadata = dict(changes.get("metadata", old["metadata"]) or {})
            history = list((old["metadata"] or {}).get("_history", []))
            history.append(
                {
                    "display_name": old["display_name"],
                    "status": old["status"],
                    "source": old["source"],
                    "source_version": old["source_version"],
                    "updated_at": old["updated_at"].isoformat(),
                }
            )
            metadata["_history"] = history
            changes["metadata"] = metadata
            session.execute(
                t.reference_data.update()
                .where(t.reference_data.c.id == int(identifier))
                .values(**changes)
            )
            return public(require(session, t.reference_data, identifier))

    def import_references(self, data: ReferenceImport) -> Data:
        inserted = reactivated = duplicates = conflicts = 0
        conflict_samples: list[Data] = []
        seen: set[tuple[str, str]] = set()
        timestamp = now()
        with self.db.transaction(serialized=True) as session:
            for item in data.items:
                key = (item.reference_type, item.external_id)
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                rows = (
                    session.execute(
                        select(t.reference_data)
                        .where(
                            t.reference_data.c.reference_type == item.reference_type,
                            t.reference_data.c.external_id == item.external_id,
                        )
                        .order_by(
                            t.reference_data.c.updated_at.desc(), t.reference_data.c.id.desc()
                        )
                    )
                    .mappings()
                    .all()
                )
                active = next((row for row in rows if row["status"] == "active"), None)
                if active is not None:
                    if active["display_name"] == item.display_name:
                        duplicates += 1
                        # 同名条目仍回填 metadata（如兵种），字典补字段后重跑导入即生效。
                        self._merge_reference_metadata(session, active, item.metadata)
                    else:
                        conflicts += 1
                        if len(conflict_samples) < 20:
                            conflict_samples.append(
                                dict(
                                    reference_type=item.reference_type,
                                    external_id=item.external_id,
                                    existing_name=active["display_name"],
                                    imported_name=item.display_name,
                                )
                            )
                    continue
                same_version = next(
                    (row for row in rows if row["source_version"] == data.source_version), None
                )
                if same_version is not None:
                    # 同版本同名说明是历史条目重新启用；异名会撞唯一键，按冲突上报。
                    if same_version["display_name"] == item.display_name:
                        session.execute(
                            t.reference_data.update()
                            .where(t.reference_data.c.id == same_version["id"])
                            .values(status=data.status, source=data.source, updated_at=timestamp)
                        )
                        reactivated += 1
                        refreshed = require(session, t.reference_data, same_version["id"])
                        self._merge_reference_metadata(session, refreshed, item.metadata)
                    else:
                        conflicts += 1
                        if len(conflict_samples) < 20:
                            conflict_samples.append(
                                dict(
                                    reference_type=item.reference_type,
                                    external_id=item.external_id,
                                    existing_name=same_version["display_name"],
                                    imported_name=item.display_name,
                                )
                            )
                    continue
                session.execute(
                    t.reference_data.insert().values(
                        reference_type=item.reference_type,
                        external_id=item.external_id,
                        display_name=item.display_name,
                        source=data.source,
                        source_version=data.source_version,
                        status=data.status,
                        metadata=dict(item.metadata or {}),
                        created_at=timestamp,
                        updated_at=timestamp,
                    )
                )
                inserted += 1
        return {
            "total": len(data.items),
            "inserted": inserted,
            "reactivated": reactivated,
            "skipped_duplicate": duplicates,
            "skipped_conflict": conflicts,
            "conflicts": conflict_samples,
        }

    @staticmethod
    def _merge_reference_metadata(session: Session, row: RowMapping, metadata: Data) -> bool:
        if not metadata:
            return False
        existing = dict(row["metadata"] or {})
        changes = {key: value for key, value in metadata.items() if existing.get(key) != value}
        if not changes:
            return False
        existing.update(changes)
        session.execute(
            t.reference_data.update()
            .where(t.reference_data.c.id == row["id"])
            .values(metadata=existing, updated_at=now())
        )
        return True

    @staticmethod
    def battle_statement(query: BattleQuery, season_id: int) -> Select[Any]:
        statement = select(t.battle).where(t.battle.c.season_id == season_id)
        if query.battle_key is not None:
            statement = statement.where(
                t.battle.c.battle_key.startswith(query.battle_key, autoescape=True)
            )
        for key in ("configuration_status", "identity_status"):
            if (value := getattr(query, key)) is not None:
                statement = statement.where(t.battle.c[key] == value)
        for key, column in (
            ("captured", t.battle.c.last_seen_at),
            ("event", t.battle.c.event_time_utc),
        ):
            for suffix, comparison in (("from", "ge"), ("to", "le")):
                value = getattr(query, f"{key}_{suffix}")
                if value is not None:
                    statement = statement.where(
                        column >= db_time(value) if comparison == "ge" else column <= db_time(value)
                    )
        hero_match = (
            select(t.battle_hero.c.id)
            .select_from(
                t.battle_hero.join(
                    t.battle_side, t.battle_hero.c.battle_side_id == t.battle_side.c.id
                )
            )
            .where(t.battle_side.c.battle_id == t.battle.c.id)
        )
        if query.hero_ref is not None:
            statement = statement.where(
                hero_match.where(t.battle_hero.c.hero_ref == query.hero_ref).exists()
            )
        if query.skill_ref is not None:
            statement = statement.where(
                hero_match.join(
                    t.battle_skill, t.battle_skill.c.battle_hero_id == t.battle_hero.c.id
                )
                .where(t.battle_skill.c.skill_ref == query.skill_ref)
                .exists()
            )
        # NPC 守军侧 = 有 side 行但无玩家身份；false 时要求攻守双方均为已命名玩家。
        if query.has_npc is not None:
            npc_side = (
                select(t.battle_side.c.id)
                .where(t.battle_side.c.battle_id == t.battle.c.id)
                .where(t.battle_side.c.player_name.is_(None))
            )
            if query.has_npc:
                statement = statement.where(npc_side.exists())
            else:
                named_side = (
                    select(t.battle_side.c.side_code)
                    .where(t.battle_side.c.battle_id == t.battle.c.id)
                    .where(t.battle_side.c.player_name.isnot(None))
                )
                statement = statement.where(
                    named_side.where(t.battle_side.c.side_code == "attack").exists(),
                    named_side.where(t.battle_side.c.side_code == "defend").exists(),
                )
        order = t.battle.c[query.sort_by]
        return statement.order_by(
            order.asc() if query.sort_order == "asc" else order.desc(), t.battle.c.id.desc()
        )

    @staticmethod
    def battle_summary(session: Session, row: RowMapping) -> Data:
        result = public(row, omit={"raw_summary_json", "source_context_key"})
        for side_code in ("attack", "defend"):
            side = (
                session.execute(
                    select(t.battle_side).where(
                        t.battle_side.c.battle_id == row["id"],
                        t.battle_side.c.side_code == side_code,
                    )
                )
                .mappings()
                .first()
            )
            result[f"{side_code}_summary"] = {
                "player_name": side["player_name"] if side else None,
                "alliance_name": side["alliance_name"] if side else None,
                # 守军等无身份侧标记为 NPC；side 行缺失时状态未知，不标记。
                "is_npc": side is not None and side["player_name"] is None,
                "hero_count": int(
                    session.scalar(
                        select(func.count())
                        .select_from(t.battle_hero)
                        .where(t.battle_hero.c.battle_side_id == side["id"])
                    )
                    or 0
                )
                if side
                else None,
            }
        return result

    @classmethod
    def _battle_lineups(cls, session: Session, rows: list[RowMapping]) -> list[Data]:
        by_id = {
            row["id"]: {
                **public(row, omit={"raw_summary_json", "source_context_key"}),
                "attack_summary": {
                    "player_name": None,
                    "alliance_name": None,
                    "hero_count": None,
                    "is_npc": False,
                    "heroes": [],
                },
                "defend_summary": {
                    "player_name": None,
                    "alliance_name": None,
                    "hero_count": None,
                    "is_npc": False,
                    "heroes": [],
                },
            }
            for row in rows
        }
        if not by_id:
            return []
        side, hero = t.battle_side, t.battle_hero
        heroes: dict[int, Data] = {}
        names = cls._reference_name("hero", hero.c.hero_ref)
        statement = (
            select(
                side.c.battle_id,
                side.c.side_code,
                side.c.player_name,
                side.c.alliance_name,
                hero.c.id,
                hero.c.hero_ref,
                hero.c.hero_level,
                hero.c.troop_code,
                hero.c.redness,
                hero.c.treasure_ref,
                hero.c.position_no,
                hero.c.position_status,
                hero.c.raw_fields,
                names.label("hero_name"),
            )
            .select_from(side.outerjoin(hero, hero.c.battle_side_id == side.c.id))
            .where(side.c.battle_id.in_(by_id))
            .order_by(side.c.battle_id, side.c.side_code, hero.c.position_no)
        )
        for record in session.execute(statement).mappings():
            summary = by_id[record["battle_id"]][f"{record['side_code']}_summary"]
            summary["player_name"] = record["player_name"]
            summary["alliance_name"] = record["alliance_name"]
            summary["is_npc"] = record["player_name"] is None
            snapshot = (record["raw_fields"] or {}).get("_screenshot_configuration")
            if record["id"] is not None:
                hero_data = public(
                    record,
                    omit={"battle_id", "side_code", "player_name", "alliance_name", "raw_fields"},
                )
                hero_data["hero_name"] = record["hero_name"] or (snapshot or {}).get("hero_name")
                hero_data["treasure_name"] = (snapshot or {}).get("treasure_name")
                hero_data["troop_type"] = (snapshot or {}).get("troop_type")
                hero_data["screenshot_configuration"] = snapshot
                hero_data["skills"] = []
                heroes[record["id"]] = hero_data
                summary["heroes"].append(hero_data)
            summary["hero_count"] = len(summary["heroes"])
        cls._resolve_troop_types(session, heroes)
        cls._resolve_treasure_names(session, heroes)
        if heroes:
            skill = t.battle_skill
            statement = (
                select(skill, cls._reference_name("skill", skill.c.skill_ref).label("skill_name"))
                .where(skill.c.battle_hero_id.in_(heroes))
                .order_by(skill.c.battle_hero_id, skill.c.slot_no)
            )
            for record in session.execute(statement).mappings():
                hero_data = heroes[record["battle_hero_id"]]
                skill_data = public(record, omit={"raw_fields"})
                snapshot = hero_data["screenshot_configuration"] or {}
                skill_data["skill_name"] = (
                    record["skill_name"] or snapshot.get(f"skill_{record['slot_no']}")
                    if record["slot_status"] != "confirmed_empty"
                    else None
                )
                hero_data["skills"].append(skill_data)
        return list(by_id.values())

    def battles(self, query: BattleQuery, *, limit: int | None = None) -> Data:
        with self.db.transaction() as session:
            season = season_context(session, query.season_id)
            if season is None:
                return page_result([], 0, query.page, query.page_size)
            rows, total = paginate(
                session,
                self.battle_statement(query, season["id"]),
                query.page,
                query.page_size,
                limit,
            )
            items = (
                self._battle_lineups(session, rows)
                if limit is None
                else [self.battle_summary(session, row) for row in rows]
            )
            items = [{**item, "season_seq": season["seq"]} for item in items]
            return page_result(items, total, query.page, query.page_size, season)

    @staticmethod
    def source_rows(session: Session, battle_id: int, season_id: int) -> list[Data]:
        rows = session.execute(
            select(t.source_message, t.battle_source_message.c.relation_type)
            .join(
                t.battle_source_message,
                t.source_message.c.id == t.battle_source_message.c.source_message_id,
            )
            .where(
                t.battle_source_message.c.battle_id == battle_id,
                t.source_message.c.season_id == season_id,
            )
            .order_by(t.source_message.c.id)
        ).mappings()
        return [
            public(
                row, omit={"raw_payload", "error_detail", "connection_key", "source_context_key"}
            )
            for row in rows
        ]

    def sources(self, identifier: str) -> Data:
        with self.db.transaction() as session:
            battle = require(session, t.battle, identifier)
            return {"items": self.source_rows(session, battle["id"], battle["season_id"])}

    @classmethod
    def battle_side_team_items(cls, session: Session, sides: list[RowMapping]) -> list[Data]:
        hero = t.battle_hero
        items: list[Data] = []
        for record in sides:
            items.append(
                {
                    "player_name": record["player_name"],
                    "alliance_name": record["alliance_name"],
                    "side_code": record["side_code"],
                    "battle_id": str(record["battle_id"]),
                    "battle_key": record["battle_key"],
                    "heroes": [],
                    "_id": record["id"],
                    "_player_ref": record["player_ref"],
                }
            )
        by_side: dict[int, list[Data]] = {item["_id"]: item["heroes"] for item in items}
        heroes: dict[int, Data] = {}
        snapshots: dict[int, Data] = {}
        if by_side:
            statement = (
                select(
                    hero.c.id,
                    hero.c.battle_side_id,
                    hero.c.hero_ref,
                    hero.c.hero_level,
                    hero.c.troop_code,
                    hero.c.redness,
                    hero.c.treasure_ref,
                    hero.c.position_no,
                    hero.c.position_status,
                    hero.c.raw_fields,
                    cls._reference_name("hero", hero.c.hero_ref).label("hero_name"),
                )
                .where(hero.c.battle_side_id.in_(by_side))
                .order_by(hero.c.battle_side_id, hero.c.position_no)
            )
            for record in session.execute(statement).mappings():
                snapshot = (record["raw_fields"] or {}).get("_screenshot_configuration") or {}
                hero_data = {
                    "position_no": record["position_no"],
                    "position_status": record["position_status"],
                    "hero_ref": record["hero_ref"],
                    "hero_name": record["hero_name"] or snapshot.get("hero_name"),
                    "hero_level": record["hero_level"],
                    # 出战兵种码随快照入库；截图补录的是该场战斗的真实兵种，优先于解码。
                    "troop_code": record["troop_code"],
                    "redness": record["redness"],
                    "troop_type": snapshot.get("troop_type"),
                    # 出战宝物引用随快照入库；截图补录名称优先，字典名在查询端覆盖。
                    "treasure_ref": record["treasure_ref"],
                    "treasure_name": snapshot.get("treasure_name"),
                    "skills": [],
                }
                heroes[record["id"]] = hero_data
                snapshots[record["id"]] = snapshot
                by_side[record["battle_side_id"]].append(hero_data)
        # 队伍库快照只存源数据（截图补录值 + 出战兵种码）；解码与字典兜底统一在查询端做。
        if heroes:
            skill = t.battle_skill
            statement = (
                select(
                    skill.c.battle_hero_id,
                    skill.c.slot_no,
                    skill.c.skill_ref,
                    skill.c.skill_level,
                    skill.c.slot_status,
                    cls._reference_name("skill", skill.c.skill_ref).label("skill_name"),
                )
                .where(skill.c.battle_hero_id.in_(heroes))
                .order_by(skill.c.battle_hero_id, skill.c.slot_no)
            )
            for record in session.execute(statement).mappings():
                snapshot = snapshots[record["battle_hero_id"]]
                heroes[record["battle_hero_id"]]["skills"].append(
                    {
                        "slot_no": record["slot_no"],
                        "skill_ref": record["skill_ref"],
                        "skill_name": (
                            record["skill_name"] or snapshot.get(f"skill_{record['slot_no']}")
                            if record["slot_status"] != "confirmed_empty"
                            else None
                        ),
                        "skill_level": record["skill_level"],
                        "slot_status": record["slot_status"],
                    }
                )
        return items

    @staticmethod
    def _resolve_team_reference_names(session: Session, heroes: list[Data]) -> None:
        """按 ref 实时解析字典名并覆盖快照；补录映射后旧队伍记录立即生效。"""
        grouped: dict[str, set[str]] = {}
        for hero in heroes:
            if hero.get("hero_ref"):
                grouped.setdefault("hero", set()).add(str(hero["hero_ref"]))
            if hero.get("treasure_ref"):
                grouped.setdefault("other", set()).add(str(hero["treasure_ref"]))
            for skill in hero.get("skills", []):
                if skill.get("skill_ref") and skill.get("slot_status") != "confirmed_empty":
                    grouped.setdefault("skill", set()).add(str(skill["skill_ref"]))
        names: dict[str, dict[str, str]] = {}
        troop_types: dict[str, str] = {}
        if "hero" in grouped:
            troop_types = Catalog._hero_troop_types(session, grouped["hero"])
        for reference_type, refs in grouped.items():
            rows = session.execute(
                select(t.reference_data.c.external_id, t.reference_data.c.display_name).where(
                    t.reference_data.c.reference_type == reference_type,
                    t.reference_data.c.external_id.in_(refs),
                    t.reference_data.c.status == "active",
                )
            ).mappings()
            names[reference_type] = {str(row["external_id"]): row["display_name"] for row in rows}
        for hero in heroes:
            hero["hero_name"] = names.get("hero", {}).get(
                str(hero.get("hero_ref")), hero.get("hero_name")
            )
            if hero.get("treasure_ref"):
                hero["treasure_name"] = names.get("other", {}).get(
                    str(hero.get("treasure_ref")), hero.get("treasure_name")
                )
            # 兵种优先级：截图补录 > 出战兵种码解码 > 字典基础兵种（兜底）。
            decoded = (
                TROOP_CODE_NAMES.get(str(hero.get("troop_code")))
                if hero.get("troop_code")
                else None
            )
            if hero.get("troop_type") is not None:
                hero["troop_type_source"] = "screenshot"
            elif decoded is not None:
                hero["troop_type"] = decoded
                hero["troop_type_source"] = "battle"
            else:
                fallback = troop_types.get(str(hero.get("hero_ref")))
                if fallback is not None:
                    hero["troop_type"] = fallback
                    hero["troop_type_source"] = "dictionary"
                else:
                    hero["troop_type_source"] = None
            for skill in hero.get("skills", []):
                if skill.get("slot_status") != "confirmed_empty":
                    skill["skill_name"] = names.get("skill", {}).get(
                        str(skill.get("skill_ref")), skill.get("skill_name")
                    )

    def player_teams(self, query: PlayerTeamQuery, *, limit: int | None = None) -> Data:
        with self.db.transaction() as session:
            season = current_season(session)
            if season is None:
                return page_result([], 0, query.page, query.page_size)
            # 队伍库在入库时已按 玩家+队伍签名 去重（NPC 与非满槽阵容不进库）。
            filters = [t.player_team.c.season_id == season["id"]]
            if query.player_name is not None:
                filters.append(
                    t.player_team.c.player_name.contains(query.player_name, autoescape=True)
                )
            if query.alliance_name is not None:
                filters.append(t.player_team.c.alliance_name == query.alliance_name)
            rows = list(
                session.execute(
                    select(t.player_team, t.battle.c.battle_key)
                    .join(t.battle, t.player_team.c.battle_id == t.battle.c.id, isouter=True)
                    .where(*filters)
                    .order_by(t.player_team.c.last_seen_at.desc(), t.player_team.c.id.desc())
                ).mappings()
            )
            items = [
                {
                    "source": "battle",
                    "observed_at": row["last_seen_at"].replace(tzinfo=UTC),
                    "player_name": row["player_name"],
                    "alliance_name": row["alliance_name"],
                    "team_name": None,
                    "side_code": None,
                    "battle_id": (str(row["battle_id"]) if row["battle_id"] is not None else None),
                    "battle_key": row["battle_key"],
                    "heroes": row["heroes"],
                    "_player_ref": row["player_ref"],
                    "_team_id": row["id"],
                }
                for row in rows
            ]
            # heroes 是入库时固化的快照；字典名按 ref 实时覆盖，补录映射即时生效。
            for item in items:
                if item["source"] == "battle":
                    self._resolve_team_reference_names(session, item["heroes"])
            stats = self._team_battle_stats(
                session,
                [int(item["_team_id"]) for item in items if item.get("_team_id") is not None],
            )
            for item in items:
                team_id = item.get("_team_id")
                item["battle_stats"] = stats.get(int(team_id)) if team_id is not None else None
            # 截图录入的队伍没有同盟字段，按同盟筛选时无法匹配。
            if query.alliance_name is None:
                filters = [t.team_observation.c.season_id == season["id"]]
                if query.player_name is not None:
                    filters.append(
                        t.team_observation.c.player_name.contains(
                            query.player_name, autoescape=True
                        )
                    )
                rows = list(
                    session.execute(
                        select(t.team_observation)
                        .where(*filters)
                        .order_by(
                            t.team_observation.c.observed_at.desc(), t.team_observation.c.id.desc()
                        )
                    ).mappings()
                )
            if query.alliance_name is None:
                for row in rows:
                    items.append(
                        {
                            "source": "team_observation",
                            "observed_at": row["observed_at"].replace(tzinfo=UTC),
                            "player_name": row["player_name"],
                            "alliance_name": None,
                            "team_name": row["team_name"],
                            "side_code": None,
                            "battle_id": None,
                            "battle_key": None,
                            "heroes": [
                                {
                                    "position_no": hero["position"],
                                    "position_status": None,
                                    "hero_ref": None,
                                    "hero_name": hero["name"],
                                    "hero_level": hero["level"],
                                    "troop_type": None,
                                    "skills": [
                                        {
                                            "slot_no": skill["slot"],
                                            "skill_ref": None,
                                            "skill_name": skill["name"],
                                            "skill_level": skill["level"],
                                            "slot_status": "configured",
                                        }
                                        for skill in hero["skills"]
                                    ],
                                }
                                for hero in row["heroes"]
                            ],
                            "_id": row["id"],
                            "_player_ref": None,
                        }
                    )
            items.sort(key=lambda item: (item["observed_at"], item["source"]), reverse=True)
            seen: set[tuple[str, tuple[Any, ...]]] = set()
            unique: list[Data] = []
            for item in items:
                identity = item["_player_ref"] or item["player_name"]
                signature = self._team_signature(item["heroes"])
                key = (identity, signature) if identity and signature else None
                if key is None or key not in seen:
                    unique.append(item)
                if key is not None:
                    seen.add(key)
            for item in unique:
                item.pop("_id", None)
                team_id = item.pop("_team_id", None)
                item["team_id"] = str(team_id) if team_id is not None else None
                del item["_player_ref"]
            if limit is not None:
                return page_result(unique, len(unique), 1, max(len(unique), 1), season)
            start = (query.page - 1) * query.page_size
            return page_result(
                unique[start : start + query.page_size],
                len(unique),
                query.page,
                query.page_size,
                season,
            )

    @staticmethod
    def _team_battle_stats(session: Session, team_ids: list[int]) -> dict[int, Data]:
        """按队伍聚合参战数与胜负平；DISTINCT battle_key 跨采集范围副本去重。"""
        if not team_ids:
            return {}
        rows = session.execute(
            select(
                t.battle_team_participation.c.player_team_id,
                func.count(distinct(t.battle.c.battle_key)).label("battles"),
                func.count(
                    distinct(case((t.battle.c.result_code == "attack_win", t.battle.c.battle_key)))
                ).label("wins"),
                func.count(
                    distinct(case((t.battle.c.result_code == "defend_win", t.battle.c.battle_key)))
                ).label("losses"),
                func.count(
                    distinct(case((t.battle.c.result_code == "draw", t.battle.c.battle_key)))
                ).label("draws"),
            )
            .select_from(
                t.battle_team_participation.join(
                    t.battle, t.battle.c.id == t.battle_team_participation.c.battle_id
                )
            )
            .where(t.battle_team_participation.c.player_team_id.in_(team_ids))
            .group_by(t.battle_team_participation.c.player_team_id)
        ).mappings()
        stats: dict[int, Data] = {}
        for row in rows:
            battles = int(row["battles"])
            stats[int(row["player_team_id"])] = {
                "battles": battles,
                "wins": int(row["wins"]),
                "losses": int(row["losses"]),
                "draws": int(row["draws"]),
                # 分母为全部参战场次（含平局与未核对）；尚无场次时比率为空。
                "win_rate": round(int(row["wins"]) / battles, 4) if battles else None,
                "draw_rate": round(int(row["draws"]) / battles, 4) if battles else None,
            }
        return stats

    def player_team_battles(self, team_id: str) -> Data:
        with self.db.transaction() as session:
            require(session, t.player_team, int(team_id))
            season = current_season(session)
            opponent = t.battle_side.alias("opponent_side")
            rows = session.execute(
                select(
                    t.battle.c.id,
                    t.battle.c.battle_key,
                    t.battle.c.last_seen_at,
                    t.battle.c.result_code,
                    t.battle_side.c.side_code,
                    opponent.c.player_name,
                    opponent.c.alliance_name,
                )
                .select_from(
                    t.battle_team_participation.join(
                        t.battle, t.battle.c.id == t.battle_team_participation.c.battle_id
                    )
                    .join(
                        t.battle_side,
                        t.battle_side.c.id == t.battle_team_participation.c.battle_side_id,
                    )
                    .join(
                        opponent,
                        (opponent.c.battle_id == t.battle.c.id)
                        & (opponent.c.id != t.battle_team_participation.c.battle_side_id),
                    )
                )
                .where(t.battle_team_participation.c.player_team_id == int(team_id))
                .order_by(t.battle.c.last_seen_at.desc(), t.battle.c.id.desc())
            ).mappings()
            items = [
                {
                    "battle_id": str(row["id"]),
                    "battle_key": row["battle_key"],
                    "occurred_at": row["last_seen_at"].replace(tzinfo=UTC),
                    "side_code": row["side_code"],
                    "result_code": row["result_code"],
                    "team_result": self._team_result(row["side_code"], row["result_code"]),
                    "opponent_name": row["player_name"],
                    "opponent_alliance": row["alliance_name"],
                }
                for row in rows
            ]
            return {"items": items, "season": season_public(season) if season is not None else None}

    @staticmethod
    def _team_result(side_code: str | None, result_code: str) -> str:
        if side_code is None or result_code == "unknown":
            return "unknown"
        if result_code == "draw":
            return "draw"
        won = (result_code == "attack_win") == (side_code == "attack")
        return "win" if won else "loss"

    def player_team_alliances(self) -> Data:
        with self.db.transaction() as session:
            season = current_season(session)
            if season is None:
                return {"items": [], "updated_at": datetime.now(UTC), "season": None}
            rows = session.execute(
                select(
                    t.player_team.c.alliance_name,
                    func.count().label("team_count"),
                    func.count(
                        distinct(
                            func.coalesce(t.player_team.c.player_ref, t.player_team.c.player_name)
                        )
                    ).label("player_count"),
                )
                .where(
                    t.player_team.c.season_id == season["id"],
                    t.player_team.c.alliance_name.is_not(None),
                    t.player_team.c.alliance_name != "",
                )
                .group_by(t.player_team.c.alliance_name)
                .order_by(func.count().desc(), t.player_team.c.alliance_name)
            ).mappings()
            return {
                "items": [
                    {
                        "alliance_name": row["alliance_name"],
                        "team_count": int(row["team_count"]),
                        "player_count": int(row["player_count"]),
                    }
                    for row in rows
                ],
                "updated_at": datetime.now(UTC),
                "season": season_public(season),
            }

    def lineup_stats(self, query: LineupStatsQuery) -> Data:
        with self.db.transaction() as session:
            record = t.lineup_battle_record
            # 玩家身份：ref 优先、无 ref 按名字；跨赛季跨采集范围合并计数。
            identity = func.concat_ws(
                ":", func.coalesce(record.c.player_ref, ""), record.c.player_name
            )
            version_rows = (
                session.execute(
                    select(
                        record.c.team_signature,
                        record.c.version_signature,
                        func.count().label("battles"),
                        func.sum(case((record.c.result_code == "win", 1), else_=0)).label("wins"),
                        func.sum(case((record.c.result_code == "loss", 1), else_=0)).label(
                            "losses"
                        ),
                        func.sum(case((record.c.result_code == "draw", 1), else_=0)).label("draws"),
                        func.count(distinct(identity)).label("player_count"),
                        func.count(distinct(record.c.season_seq)).label("season_count"),
                        func.max(record.c.last_seen_at).label("last_seen_at"),
                    )
                    .group_by(record.c.team_signature, record.c.version_signature)
                    .order_by(func.count().desc(), record.c.version_signature)
                )
                .mappings()
                .all()
            )
            team_rows = (
                session.execute(
                    select(
                        record.c.team_signature,
                        func.count().label("battles"),
                        func.sum(case((record.c.result_code == "win", 1), else_=0)).label("wins"),
                        func.sum(case((record.c.result_code == "loss", 1), else_=0)).label(
                            "losses"
                        ),
                        func.sum(case((record.c.result_code == "draw", 1), else_=0)).label("draws"),
                        func.count(distinct(identity)).label("player_count"),
                        func.count(distinct(record.c.season_seq)).label("season_count"),
                        func.max(record.c.last_seen_at).label("last_seen_at"),
                    )
                    .group_by(record.c.team_signature)
                    .order_by(func.count().desc(), record.c.team_signature)
                )
                .mappings()
                .all()
            )
            signatures = {row["team_signature"] for row in team_rows}
            signatures.update(row["version_signature"] for row in version_rows)
            group_map: dict[str, Data] = {}
            hero_refs: set[str] = set()
            skill_refs: set[str] = set()
            if signatures:
                for row in session.execute(
                    select(
                        t.lineup_group.c.signature,
                        t.lineup_group.c.heroes_json,
                        t.lineup_group.c.skills_json,
                    ).where(t.lineup_group.c.signature.in_(signatures))
                ).mappings():
                    group_map[row["signature"]] = {
                        "heroes_json": row["heroes_json"] or [],
                        "skills_json": row["skills_json"] or [],
                    }
                    for hero in row["heroes_json"] or []:
                        if hero.get("hero_ref"):
                            hero_refs.add(str(hero["hero_ref"]))
                    for skill in row["skills_json"] or []:
                        if skill.get("skill_ref"):
                            skill_refs.add(str(skill["skill_ref"]))
            hero_names = self._reference_names(session, "hero", hero_refs)
            skill_names = self._reference_names(session, "skill", skill_refs)
            versions_by_team: dict[str, list[Data]] = {}
            for row in version_rows:
                team_group = group_map.get(row["team_signature"], {})
                version_group = group_map.get(row["version_signature"], team_group)
                versions_by_team.setdefault(row["team_signature"], []).append(
                    {
                        "signature": row["version_signature"],
                        "heroes": _lineup_hero_views(
                            team_group.get("heroes_json", []),
                            hero_names,
                            version_group.get("skills_json", []),
                            skill_names,
                        ),
                        "battle_stats": _lineup_battle_stats(row),
                        "player_count": int(row["player_count"]),
                        "season_count": int(row["season_count"]),
                        "last_seen_at": (
                            row["last_seen_at"].replace(tzinfo=UTC) if row["last_seen_at"] else None
                        ),
                    }
                )
            items: list[Data] = []
            for row in team_rows:
                team_group = group_map.get(row["team_signature"], {})
                items.append(
                    {
                        "signature": row["team_signature"],
                        "heroes": _lineup_hero_views(team_group.get("heroes_json", []), hero_names),
                        "battle_stats": _lineup_battle_stats(row),
                        "player_count": int(row["player_count"]),
                        "season_count": int(row["season_count"]),
                        "last_seen_at": (
                            row["last_seen_at"].replace(tzinfo=UTC) if row["last_seen_at"] else None
                        ),
                        "versions": versions_by_team.get(row["team_signature"], []),
                    }
                )
            needle = query.hero_name.lower() if query.hero_name else None
            if needle:
                items = [
                    item
                    for item in items
                    if any(
                        (hero["hero_name"] and needle in hero["hero_name"].lower())
                        or hero["hero_ref"] == needle
                        for hero in item["heroes"]
                    )
                ]
            items = [item for item in items if item["battle_stats"]["battles"] >= query.min_battles]
            if query.sort_by != "battles":
                # 率降序，场次与签名次序保证平局率并列时结果确定。
                items.sort(
                    key=lambda item: (
                        item["battle_stats"][query.sort_by] or 0.0,
                        item["battle_stats"]["battles"],
                        item["signature"],
                    ),
                    reverse=True,
                )
            total = len(items)
            start = (query.page - 1) * query.page_size
            return page_result(
                items[start : start + query.page_size], total, query.page, query.page_size
            )

    @staticmethod
    def _reference_names(session: Session, reference_type: str, refs: set[str]) -> dict[str, str]:
        if not refs:
            return {}
        rows = session.execute(
            select(t.reference_data.c.external_id, t.reference_data.c.display_name)
            .where(
                t.reference_data.c.reference_type == reference_type,
                t.reference_data.c.external_id.in_(refs),
                t.reference_data.c.status == "active",
            )
            .order_by(t.reference_data.c.updated_at.desc(), t.reference_data.c.id.desc())
        ).all()
        names: dict[str, str] = {}
        for external_id, display_name in rows:
            names.setdefault(str(external_id), display_name)
        return names

    @staticmethod
    def _team_signature(heroes: list[Data]) -> tuple[Any, ...]:
        return tuple(
            (
                hero["position_no"],
                hero["hero_ref"],
                tuple(
                    (skill["slot_no"], skill["skill_ref"], skill["slot_status"])
                    for skill in sorted(hero["skills"], key=lambda skill: skill["slot_no"])
                ),
            )
            for hero in sorted(heroes, key=lambda hero: hero["position_no"])
        )

    @staticmethod
    def is_full_lineup(heroes: list[Data]) -> bool:
        # 主力队伍：3 个武将齐全且每将 3 个战法槽全部已配置。
        return len(heroes) == 3 and all(
            len(hero["skills"]) == 3
            and all(
                skill["slot_status"] == "configured" and skill["skill_ref"] is not None
                for skill in hero["skills"]
            )
            for hero in heroes
        )

    @staticmethod
    def _team_identity(heroes: list[Data]) -> tuple[Any, ...]:
        # 队伍库身份 = 三武将及站位；战法/等级/红度差异只刷新快照，不拆分队伍版本。
        return tuple(
            (hero["position_no"], hero["hero_ref"] or hero.get("hero_name"))
            for hero in sorted(heroes, key=lambda hero: hero["position_no"])
        )

    @staticmethod
    def team_signature_hash(heroes: list[Data]) -> bytes:
        payload = json.dumps(
            Catalog._team_identity(heroes), ensure_ascii=False, separators=(",", ":")
        )
        return sha256(payload.encode("utf-8")).digest()

    @staticmethod
    def _reference_name(reference_type: str, external_id: Any) -> Any:
        return (
            select(t.reference_data.c.display_name)
            .where(
                t.reference_data.c.reference_type == reference_type,
                t.reference_data.c.external_id == external_id,
                t.reference_data.c.status == "active",
            )
            .order_by(t.reference_data.c.updated_at.desc(), t.reference_data.c.id.desc())
            .limit(1)
            .scalar_subquery()
        )

    @staticmethod
    def _resolve_treasure_names(session: Session, heroes: dict[Any, Data]) -> None:
        """统一宝物展示名：截图补录 > 资料映射（other 类型）；都没有时保留 ref 由前端显示 ID。"""
        pending: set[str] = set()
        for data in heroes.values():
            if data.get("treasure_ref") and not data.get("treasure_name"):
                pending.add(str(data["treasure_ref"]))
        if not pending:
            return
        rows = session.execute(
            select(t.reference_data.c.external_id, t.reference_data.c.display_name).where(
                t.reference_data.c.reference_type == "other",
                t.reference_data.c.external_id.in_(pending),
                t.reference_data.c.status == "active",
            )
        ).mappings()
        names = {str(row["external_id"]): row["display_name"] for row in rows}
        for data in heroes.values():
            ref = data.get("treasure_ref")
            if ref and not data.get("treasure_name"):
                data["treasure_name"] = names.get(str(ref))

    @classmethod
    def _resolve_troop_types(cls, session: Session, heroes: dict[Any, Data]) -> None:
        """统一兵种展示值与来源：截图补录 > 战报出战兵种码 > 字典基础兵种。"""
        pending_refs: set[str] = set()
        for data in heroes.values():
            code = data.get("troop_code")
            decoded = TROOP_CODE_NAMES.get(str(code)) if code else None
            if data.get("troop_type") is not None:
                data["troop_type_source"] = "screenshot"
            elif decoded is not None:
                data["troop_type"] = decoded
                data["troop_type_source"] = "battle"
            elif data.get("hero_ref"):
                pending_refs.add(str(data["hero_ref"]))
            else:
                data["troop_type_source"] = None
        dictionary = cls._hero_troop_types(session, pending_refs) if pending_refs else {}
        for data in heroes.values():
            if data.get("troop_type") is None:
                fallback = dictionary.get(str(data.get("hero_ref")))
                if fallback is not None:
                    data["troop_type"] = fallback
                    data["troop_type_source"] = "dictionary"

    @staticmethod
    def _hero_troop_types(session: Session, refs: set[str]) -> dict[str, str]:
        """按官网字典 metadata.troop_type 解析基础兵种（骑/步/弓）；取最新版本。"""
        if not refs:
            return {}
        rows = session.execute(
            select(t.reference_data.c.external_id, t.reference_data.c.metadata)
            .where(
                t.reference_data.c.reference_type == "hero",
                t.reference_data.c.external_id.in_(refs),
                t.reference_data.c.status == "active",
            )
            .order_by(t.reference_data.c.updated_at.desc(), t.reference_data.c.id.desc())
        ).mappings()
        result: dict[str, str] = {}
        for row in rows:
            value = (row["metadata"] or {}).get("troop_type")
            if isinstance(value, str) and value:
                result.setdefault(str(row["external_id"]), value)
        return result

    @classmethod
    def name(cls, session: Session, reference_type: str, external_id: str | None) -> str | None:
        if external_id is None:
            return None
        value = session.scalar(select(cls._reference_name(reference_type, external_id)))
        return str(value) if value is not None else None

    def battle_detail(self, identifier: str) -> Data:
        with self.db.transaction() as session:
            battle = require(session, t.battle, identifier)
            result = public(battle, omit={"raw_summary_json", "source_context_key"})
            sides = []
            heroes_by_id: dict[int, Data] = {}
            for side in session.execute(
                select(t.battle_side)
                .where(t.battle_side.c.battle_id == battle["id"])
                .order_by(t.battle_side.c.side_code)
            ).mappings():
                side_data = public(side, omit={"raw_fields"})
                side_data["is_npc"] = side["player_name"] is None
                side_data["screenshot_nickname"] = (side["raw_fields"] or {}).get(
                    "_screenshot_nickname"
                )
                heroes = []
                for hero in session.execute(
                    select(t.battle_hero)
                    .where(t.battle_hero.c.battle_side_id == side["id"])
                    .order_by(t.battle_hero.c.position_no)
                ).mappings():
                    hero_data = public(hero, omit={"raw_fields"})
                    screenshot = (hero["raw_fields"] or {}).get("_screenshot_configuration")
                    hero_data["screenshot_configuration"] = screenshot
                    hero_data["hero_name"] = self.name(session, "hero", hero["hero_ref"]) or (
                        screenshot or {}
                    ).get("hero_name")
                    hero_data["treasure_name"] = (screenshot or {}).get("treasure_name")
                    hero_data["troop_type"] = (screenshot or {}).get("troop_type")
                    heroes_by_id[hero["id"]] = hero_data
                    skills = []
                    for skill in session.execute(
                        select(t.battle_skill)
                        .where(t.battle_skill.c.battle_hero_id == hero["id"])
                        .order_by(t.battle_skill.c.slot_no)
                    ).mappings():
                        skill_data = public(skill, omit={"raw_fields"})
                        skill_data["skill_name"] = (
                            self.name(session, "skill", skill["skill_ref"])
                            or (screenshot or {}).get(f"skill_{skill['slot_no']}")
                            if skill["slot_status"] != "confirmed_empty"
                            else None
                        )
                        skills.append(skill_data)
                    hero_data["skills"] = skills
                    hero_data["stats"] = [
                        public(stat, omit={"raw_fragment"})
                        for stat in session.execute(
                            select(t.battle_stat).where(
                                t.battle_stat.c.battle_hero_id == hero["id"]
                            )
                        ).mappings()
                    ]
                    heroes.append(hero_data)
                side_data["heroes"] = heroes
                sides.append(side_data)
            self._resolve_troop_types(session, heroes_by_id)
            self._resolve_treasure_names(session, heroes_by_id)
            result["sides"] = sides
            result["sources"] = [
                {**source, "source_message_id": source["id"]}
                for source in self.source_rows(session, battle["id"], battle["season_id"])
            ]
            season_row = require(session, t.season, battle["season_id"])
            result["season"] = season_public(season_row)
            return result

    @staticmethod
    def siege_statement(query: SiegeQuery, season_id: int) -> Select[Any]:
        statement = select(t.siege_event).where(t.siege_event.c.season_id == season_id)
        for key in ("city_ref", "city_name", "event_status", "coverage_status"):
            if (value := getattr(query, key)) is not None:
                statement = statement.where(t.siege_event.c[key] == value)
        if query.event_from is not None:
            statement = statement.where(t.siege_event.c.event_time_utc >= db_time(query.event_from))
        if query.event_to is not None:
            statement = statement.where(t.siege_event.c.event_time_utc <= db_time(query.event_to))
        return statement.order_by(t.siege_event.c.last_seen_at.desc(), t.siege_event.c.id.desc())

    @staticmethod
    def observations(
        session: Session, siege_id: int
    ) -> tuple[list[RowMapping], int | None, int | None]:
        rows = list(
            session.execute(
                select(t.siege_participation).where(
                    t.siege_participation.c.siege_event_id == siege_id
                )
            ).mappings()
        )
        observed = [row for row in rows if row["participation_status"] == "observed"]
        members = {row["participant_ref"] for row in observed if row["participant_ref"] is not None}
        teams = {
            (row["participant_ref"], row["team_ref"])
            for row in observed
            if row["participant_ref"] is not None and row["team_ref"] is not None
        }
        member_count = (
            len(members) if all(row["participant_ref"] is not None for row in observed) else None
        )
        team_count = (
            len(teams)
            if all(
                row["participant_ref"] is not None and row["team_ref"] is not None
                for row in observed
            )
            else None
        )
        return rows, member_count, team_count

    def sieges(self, query: SiegeQuery, *, limit: int | None = None) -> Data:
        with self.db.transaction() as session:
            season = season_context(session, query.season_id)
            if season is None:
                result = page_result([], 0, query.page, query.page_size)
            else:
                rows, total = paginate(
                    session,
                    self.siege_statement(query, season["id"]),
                    query.page,
                    query.page_size,
                    limit,
                )
                items = []
                for row in rows:
                    item = public(row, omit={"raw_fields", "source_context_key"})
                    _, members, teams = self.observations(session, row["id"])
                    item.update(observed_participant_count=members, observed_team_count=teams)
                    items.append(item)
                result = page_result(items, total, query.page, query.page_size, season)
            result["validation_status"] = "awaiting_real_samples"
            result["coverage_status"] = "unknown"
            return result

    def siege_detail(self, identifier: str) -> Data:
        with self.db.transaction() as session:
            row = require(session, t.siege_event, identifier)
            result = public(row, omit={"raw_fields", "source_context_key"})
            observations, members, teams = self.observations(session, row["id"])
            result["participations"] = [public(item, omit={"raw_fields"}) for item in observations]
            sources = session.execute(
                select(t.source_message, t.siege_source_message.c.relation_type)
                .join(
                    t.siege_source_message,
                    t.source_message.c.id == t.siege_source_message.c.source_message_id,
                )
                .where(
                    t.siege_source_message.c.siege_event_id == row["id"],
                    t.source_message.c.season_id == row["season_id"],
                )
            ).mappings()
            result["sources"] = [
                public(
                    item,
                    omit={"raw_payload", "error_detail", "connection_key", "source_context_key"},
                )
                for item in sources
            ]
            result["coverage"] = {
                "observed_participant_count": members,
                "observed_team_count": teams,
                "explanation": "仅覆盖客户端已收到的记录；攻城真实协议样本尚待核对",
            }
            return result
