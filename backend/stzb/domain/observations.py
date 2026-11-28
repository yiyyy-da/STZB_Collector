"""保存用户核对的可见数据，始终隔离在对应赛季。"""

from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from stzb.api.inputs import (
    BattleConfigurationConfirmation,
    BattleHeroConfirmation,
    BattleNicknames,
    PageQuery,
    ScreenshotConfirmation,
    TeamObservationCreate,
)
from stzb.core.errors import AppError
from stzb.core.events import EventBus
from stzb.domain.catalog import (
    Catalog,
    Data,
    current_season,
    now,
    page_result,
    paginate,
    public,
    require,
)
from stzb.storage import tables as t


def _require_active(session: Session, season_id: str) -> None:
    season = current_season(session)
    if season is None or season["status"] != "active" or str(season["id"]) != season_id:
        raise AppError(
            "season_state_conflict", "赛季已变化或不接受写入，请刷新页面", status_code=409
        )


class Observations:
    def __init__(self, catalog: Catalog, events: EventBus) -> None:
        self.catalog = catalog
        self.events = events

    def add_nicknames(self, battle_id: str, data: BattleNicknames) -> Data:
        return self._supplement(
            battle_id, data, [("attack", data.attack, []), ("defend", data.defend, [])]
        )

    def add_configuration(self, battle_id: str, data: BattleConfigurationConfirmation) -> Data:
        return self._supplement(battle_id, data, [(data.side_code, data.player_name, data.heroes)])

    def _supplement(
        self,
        battle_id: str,
        data: ScreenshotConfirmation,
        updates: list[tuple[Literal["attack", "defend"], str | None, list[BattleHeroConfirmation]]],
    ) -> Data:
        changed = False
        confirmed_at = now()
        source = {
            "image_sha256": data.image_sha256,
            "ocr_version": data.ocr_version,
            "confirmed_at": confirmed_at.isoformat() + "Z",
        }
        battle_id_int = int(battle_id)
        with self.catalog.db.transaction(serialized=True) as session:
            battle = require(session, t.battle, battle_id_int)
            season_id = str(battle["season_id"])
            _require_active(session, season_id)
            sides = {
                row["side_code"]: row
                for row in session.execute(
                    select(t.battle_side).where(t.battle_side.c.battle_id == battle_id_int)
                ).mappings()
            }
            for side_code, nickname, heroes in updates:
                if nickname is None and not heroes:
                    continue
                side = sides.get(side_code)
                if side is None:
                    raise AppError(
                        "battle_side_unavailable", "该阵营没有已采集的快照", status_code=409
                    )
                if nickname is not None and side["player_name"] != nickname:
                    if side["player_name"] is not None:
                        raise AppError(
                            "battle_nickname_conflict",
                            "该阵营已保存不同的昵称，请核对战报与攻守方",
                            status_code=409,
                            details={"side": side_code},
                        )
                    fields = dict(side["raw_fields"] or {})
                    fields["_screenshot_nickname"] = source
                    session.execute(
                        t.battle_side.update()
                        .where(t.battle_side.c.id == side["id"])
                        .values(player_name=nickname, raw_fields=fields)
                    )
                    changed = True
                if heroes and self._supplement_heroes(session, side["id"], heroes, source):
                    changed = True
            if changed:
                session.execute(
                    t.battle.update()
                    .where(t.battle.c.id == battle_id_int)
                    .values(updated_at=confirmed_at)
                )
        if changed:
            self.events.publish("battle.updated", battle_id, season_id)
        return self.catalog.battle_detail(battle_id)

    def _supplement_heroes(
        self,
        session: Session,
        side_id: int,
        heroes: list[BattleHeroConfirmation],
        source: dict[str, str],
    ) -> bool:
        table = t.battle_hero
        rows = {
            row["id"]: row
            for row in session.execute(
                select(table).where(table.c.battle_side_id == side_id)
            ).mappings()
        }
        positions = {
            snapshot["position"]: hero_id
            for hero_id, row in rows.items()
            if (snapshot := (row["raw_fields"] or {}).get("_screenshot_configuration", {}))
            and snapshot.get("position")
        }
        changed = False
        for hero in heroes:
            hero_id = int(hero.hero_id)
            row = rows.get(hero_id)
            if row is None:
                raise AppError("battle_hero_mismatch", "所选武将不属于该战报阵营", status_code=409)
            fields = dict(row["raw_fields"] or {})
            recorded = dict(fields.get("_screenshot_configuration") or {})
            requested = hero.model_dump(exclude={"hero_id"}, exclude_none=True)
            known = self._known_hero_names(session, hero_id, row["hero_ref"])
            for key, value in requested.items():
                previous = recorded.get(key, known.get(key))
                if previous is not None and previous != value:
                    self._configuration_conflict(hero.hero_id, key)
            if hero.position is not None:
                owner = positions.setdefault(hero.position, hero_id)
                if owner != hero_id:
                    self._configuration_conflict(hero.hero_id, "position")
            additions = {key: value for key, value in requested.items() if key not in recorded}
            if not additions:
                continue
            recorded.update(additions)
            recorded["sources"] = [
                *recorded.get("sources", []),
                {**source, "fields": sorted(additions)},
            ]
            fields["_screenshot_configuration"] = recorded
            session.execute(table.update().where(table.c.id == hero_id).values(raw_fields=fields))
            changed = True
        return changed

    def _known_hero_names(
        self, session: Session, hero_id: int, hero_ref: str
    ) -> dict[str, str | None]:
        result = {"hero_name": self.catalog.name(session, "hero", hero_ref)}
        for slot, ref, status in session.execute(
            select(
                t.battle_skill.c.slot_no, t.battle_skill.c.skill_ref, t.battle_skill.c.slot_status
            ).where(t.battle_skill.c.battle_hero_id == hero_id)
        ):
            # 空槽用不可由输入提交的空字符串表示，提交名称时会显式冲突。
            result[f"skill_{slot}"] = (
                "" if status == "confirmed_empty" else self.catalog.name(session, "skill", ref)
            )
        return result

    @staticmethod
    def _configuration_conflict(hero_id: str, field: str) -> None:
        raise AppError(
            "battle_configuration_conflict",
            "补录与已有配置或站位冲突，请核对战报和武将",
            status_code=409,
            details={"hero_id": hero_id, "field": field},
        )

    def create_team(self, data: TeamObservationCreate) -> Data:
        values = dict(
            season_id=int(data.season_id),
            submission_key=data.submission_id.bytes,
            player_name=data.player_name,
            team_name=data.team_name,
            heroes=[
                hero.model_dump(mode="json")
                for hero in sorted(data.heroes, key=lambda item: item.position)
            ],
            image_sha256=bytes.fromhex(data.image_sha256),
            ocr_version=data.ocr_version,
        )
        with self.catalog.db.transaction(serialized=True) as session:
            _require_active(session, data.season_id)
            table = t.team_observation
            existing = (
                session.execute(
                    select(table).where(
                        table.c.season_id == values["season_id"],
                        table.c.submission_key == values["submission_key"],
                    )
                )
                .mappings()
                .first()
            )
            if existing is not None:
                if any(existing[key] != value for key, value in values.items()):
                    raise AppError(
                        "team_submission_conflict",
                        "该截图已提交不同内容，请重新选择截图",
                        status_code=409,
                    )
                return public(existing, omit={"submission_key"})
            result = session.connection().execute(
                table.insert().values(**values, observed_at=now())
            )
            assert result.inserted_primary_key is not None
            return public(
                require(session, table, result.inserted_primary_key[0]), omit={"submission_key"}
            )

    def list_teams(self, query: PageQuery) -> Data:
        with self.catalog.db.transaction() as session:
            season = current_season(session)
            if season is None:
                return page_result([], 0, query.page, query.page_size)
            table = t.team_observation
            statement = (
                select(table)
                .where(table.c.season_id == season["id"])
                .order_by(table.c.observed_at.desc(), table.c.id.desc())
            )
            rows, total = paginate(session, statement, query.page, query.page_size)
            return page_result(
                [public(row, omit={"submission_key"}) for row in rows],
                total,
                query.page,
                query.page_size,
                season,
            )
