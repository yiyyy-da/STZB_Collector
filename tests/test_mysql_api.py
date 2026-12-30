"""真实 MySQL 集成测试。测试数据是合成夹具，不代表游戏协议验证。"""

import asyncio
import io
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from httpx import ASGITransport, AsyncClient, ConnectError, ConnectTimeout
from openpyxl import load_workbook
from pydantic import SecretStr
from sqlalchemy import delete, event, func, inspect, select, text
from sqlalchemy.engine import make_url

from stzb.core.config import PROJECT_ROOT, Settings
from stzb.core.errors import AppError
from stzb.core.events import EventBus
from stzb.domain.catalog import now
from stzb.domain.ingestion import (
    RESULT_CODES,
    BattleIngestor,
    IngestMessage,
    IngestOutcome,
)
from stzb.domain.lifecycle import Seasons
from stzb.main import create_app
from stzb.parser import PARSER_VERSION
from stzb.protocol import DecodedFrame
from stzb.storage import tables as t
from stzb.storage.database import Database, create_mysql_engine

pytestmark = pytest.mark.mysql


@pytest.fixture(scope="session")
def mysql_url() -> Iterator[str]:
    supplied = os.environ.get("STZB_TEST_DATABASE_URL")
    if not supplied:
        pytest.skip("未配置 MySQL 测试连接")
    base = make_url(supplied)
    schema = "stzb_test_api_" + uuid4().hex
    admin = create_mysql_engine(
        SecretStr(base.set(database=None).render_as_string(hide_password=False))
    )
    with admin.begin() as connection:
        connection.execute(
            text(f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        )
    url = base.set(database=schema).render_as_string(hide_password=False)
    previous = os.environ.get("STZB_MIGRATION_DATABASE_URL")
    os.environ["STZB_MIGRATION_DATABASE_URL"] = url
    try:
        command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
        yield url
    finally:
        if previous is None:
            os.environ.pop("STZB_MIGRATION_DATABASE_URL", None)
        else:
            os.environ["STZB_MIGRATION_DATABASE_URL"] = previous
        with admin.begin() as connection:
            connection.execute(text(f"DROP DATABASE `{schema}`"))
        admin.dispose()


@pytest.fixture
def db(mysql_url: str) -> Iterator[Database]:
    database = Database(SecretStr(mysql_url))
    assert database.engine is not None
    with database.engine.begin() as connection:
        for table in reversed(t.season.metadata.sorted_tables):
            connection.execute(delete(table))
    try:
        yield database
    finally:
        database.dispose()


@pytest.fixture
async def api(db: Database, mysql_url: str, tmp_path: Path) -> AsyncIterator[AsyncClient]:
    settings = Settings(
        _env_file=None,
        database_url=mysql_url,
        data_dir=tmp_path / "data",
        tshark_path="G:/Wireshark/tshark.exe",
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://testserver") as client,
    ):
        client.test_settings = settings
        client.test_app = app
        yield client


async def create_season(api: AsyncClient) -> str:
    response = await api.post(
        "/api/seasons",
        json={
            "server_key": "test-server",
            "season_key": "test-season",
            "display_name": "合成测试赛季",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_cleanup_preview_is_read_only(api: AsyncClient) -> None:
    identifier = await create_season(api)
    response = await api.get(f"/api/seasons/{identifier}/cleanup-preview")
    assert response.status_code == 200
    body = response.json()
    assert body["season_id"] == identifier
    assert body["status"] == "active"
    assert body["estimated_counts"] == {
        "battles": 0,
        "source_messages": 0,
        "siege_events": 0,
        "artifacts": 0,
        "capture_sessions": 0,
        "roster_snapshots": 0,
        "team_observations": 0,
        "player_teams": 0,
    }
    current = (await api.get("/api/seasons/current")).json()["season"]
    assert current["status"] == "active"
    assert current["cleanup"] is None
    seed_battle(api.test_app.state.database, identifier)
    populated = (await api.get(f"/api/seasons/{identifier}/cleanup-preview")).json()
    assert populated["estimated_counts"]["battles"] == 1
    assert populated["estimated_counts"]["source_messages"] == 1
    assert populated["estimated_counts"]["capture_sessions"] == 1
    assert (await api.get("/api/battles")).json()["total"] == 1
    missing = await api.get("/api/seasons/18446744073709551615/cleanup-preview")
    assert missing.status_code == 404


async def test_screenshot_confirmation_is_scoped_and_cleanup_removes_observations(
    api: AsyncClient, db: Database
) -> None:
    season_id = await create_season(api)
    battle_id = seed_battle(db, season_id)
    with db.transaction() as session:
        session.execute(t.battle_side.update().values(player_name=None))
        session.execute(
            t.battle_side.insert().values(
                battle_id=int(battle_id), side_code="defend", player_name="已记录"
            )
        )
    screenshot = {
        "image_sha256": "ab" * 32,
        "ocr_version": "windows-ocr-zh-hans-1",
        "confirm": True,
    }
    nicknames = f"/api/battles/{battle_id}/screenshot-nicknames"
    rejected = await api.post(
        nicknames, json={**screenshot, "attack": "待保存", "defend": "不一致"}
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"]["code"] == "battle_nickname_conflict"
    detail = (await api.get(f"/api/battles/{battle_id}")).json()
    assert detail["sides"][0]["player_name"] is None
    accepted = await api.post(nicknames, json={**screenshot, "attack": "待保存"})
    assert accepted.status_code == 200, accepted.text
    side = accepted.json()["sides"][0]
    assert side["player_name"] == "待保存"
    assert side["player_ref"] is None
    assert side["screenshot_nickname"]["image_sha256"] == screenshot["image_sha256"]
    assert side["heroes"][0]["hero_ref"] == "100794"
    assert (await api.get("/api/battles")).json()["items"][0]["attack_summary"][
        "player_name"
    ] == "待保存"

    teams = "/api/team-observations"
    data = {
        **screenshot,
        "season_id": season_id,
        "submission_id": str(uuid4()),
        "player_name": "待保存",
        "heroes": [
            {
                "position": 2,
                "name": "测试武将",
                "skills": [
                    {"slot": 2, "name": "测试战法", "level": 0},
                ],
            }
        ],
    }
    wrong_season = await api.post(teams, json={**data, "season_id": "9007199254740993"})
    assert wrong_season.status_code == 409
    saved = await api.post(teams, json=data)
    assert saved.status_code == 201, saved.text
    assert (await api.post(teams, json=data)).json()["id"] == saved.json()["id"]
    assert (await api.post(teams, json={**data, "player_name": "不同昵称"})).status_code == 409
    listing = (await api.get(teams)).json()
    assert listing["total"] == 1
    assert listing["items"][0]["observed_at"].endswith("Z")
    hero = listing["items"][0]["heroes"][0]
    assert hero["position"] == 2 and hero["level"] is None and hero["skills"][0]["level"] == 0
    preview = (await api.get(f"/api/seasons/{season_id}/cleanup-preview")).json()
    assert preview["estimated_counts"]["team_observations"] == 1

    seasons = api.test_app.state.services.seasons
    seasons.begin_close(season_id)
    assert (await api.post(teams, json=data)).status_code == 409
    assert (await api.post(nicknames, json={**screenshot, "attack": "待保存"})).status_code == 409
    seasons.clean(season_id)
    assert (await api.get(teams)).json()["total"] == 0
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.team_observation)) == 0


async def test_player_teams_merges_battle_and_observations(api: AsyncClient, db: Database) -> None:
    season_id = await create_season(api)
    seed_battle(db, season_id, identifier=9007199254740993)
    seed_battle(db, season_id, identifier=9007199254740995)
    with db.transaction() as session:
        session.execute(
            t.battle.update()
            .where(t.battle.c.id == 9007199254740993)
            .values(last_seen_at=now() + timedelta(hours=2))
        )
        session.execute(
            t.battle_side.update()
            .where(
                t.battle_side.c.battle_id == 9007199254740993,
                t.battle_side.c.side_code == "attack",
            )
            .values(player_name="刘备主力一队")
        )
        session.execute(
            t.battle_side.insert().values(
                battle_id=9007199254740993, side_code="defend", player_name="张甲三队"
            )
        )
        attack_one = session.scalar(
            select(t.battle_side.c.id).where(
                t.battle_side.c.battle_id == 9007199254740993,
                t.battle_side.c.side_code == "attack",
            )
        )
        # 不满槽队伍：seed 仅 1 武将，再补 1 个无战法武将，应被主力过滤排除。
        session.execute(
            t.battle_side.update()
            .where(
                t.battle_side.c.battle_id == 9007199254740995,
                t.battle_side.c.side_code == "attack",
            )
            .values(player_name="刘备主力二队")
        )
        session.execute(
            t.battle_hero.insert().values(
                battle_side_id=session.scalar(
                    select(t.battle_side.c.id).where(
                        t.battle_side.c.battle_id == 9007199254740995,
                        t.battle_side.c.side_code == "attack",
                    )
                ),
                position_no=2,
                hero_ref="888888",
                position_status="confirmed",
            )
        )
        defend_two = (
            session.connection()
            .execute(
                t.battle_side.insert().values(
                    battle_id=9007199254740995, side_code="defend", player_name="张_三队"
                )
            )
            .inserted_primary_key[0]
        )
        # NPC 战报（土地/城池守军形态）：守方无名，整场应被排除。
        session.execute(
            t.battle.insert().values(
                id=9007199254740997,
                season_id=int(season_id),
                identity_scope_key="synthetic:test:9007199254740997",
                battle_key="003104195",
                identity_status="verified",
                configuration_status="complete",
                first_seen_at=now(),
                last_seen_at=now() + timedelta(hours=3),
            )
        )
        npc_attack = (
            session.connection()
            .execute(
                t.battle_side.insert().values(
                    battle_id=9007199254740997, side_code="attack", player_name="刘备开荒队"
                )
            )
            .inserted_primary_key[0]
        )
        session.execute(
            t.battle_side.insert().values(
                battle_id=9007199254740997, side_code="defend", player_name=None
            )
        )
    fill_side_lineup(db, attack_one)
    fill_side_lineup(db, defend_two)
    fill_side_lineup(db, npc_attack)
    for reference_type, external_id, display_name in (
        ("hero", "100794", "参考武将"),
        ("skill", "200269", "参考战法"),
    ):
        created = await api.post(
            "/api/references",
            json={
                "reference_type": reference_type,
                "external_id": external_id,
                "display_name": display_name,
                "source": "合成测试",
                "status": "active",
            },
        )
        assert created.status_code == 201, created.text
    # 同名重复导入仍回填 metadata（兵种），模拟字典脚本重跑。
    imported = await api.post(
        "/api/references/import",
        json={
            "items": [
                {
                    "reference_type": "hero",
                    "external_id": "100794",
                    "display_name": "参考武将",
                    "metadata": {"troop_type": "骑", "troop_types_advanced": ["重骑兵", "铁骑兵"]},
                }
            ],
            "source": "官网字典",
            "source_version": "hero-extra-test-1",
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["skipped_duplicate"] == 1
    sync_player_teams(db, season_id, 9007199254740993, 9007199254740995, 9007199254740997)
    screenshot = {
        "image_sha256": "cd" * 32,
        "ocr_version": "windows-ocr-zh-hans-1",
        "confirm": True,
    }
    saved = await api.post(
        "/api/team-observations",
        json={
            **screenshot,
            "season_id": season_id,
            "submission_id": str(uuid4()),
            "player_name": "刘备的截图队伍",
            "team_name": "截图一队",
            "heroes": [
                {
                    "position": 2,
                    "name": "截图武将",
                    "skills": [{"slot": 2, "name": "截图战法", "level": 0}],
                }
            ],
        },
    )
    assert saved.status_code == 201, saved.text

    all_teams = await api.get("/api/player-teams")
    assert all_teams.status_code == 200, all_teams.text
    # 无筛选 = 当前赛季全部队伍：993 攻方 + 995 守方（补满阵容）+ 截图录入。
    assert all_teams.json()["total"] == 3
    assert {item["player_name"] for item in all_teams.json()["items"]} == {
        "刘备主力一队",
        "张_三队",
        "刘备的截图队伍",
    }

    result = (await api.get("/api/player-teams", params={"player_name": "刘备"})).json()
    assert result["total"] == 2
    assert result["season"]["id"] == season_id
    sources = [(item["source"], item["side_code"], item["battle_key"]) for item in result["items"]]
    assert sources == [
        ("battle", None, "003104194"),
        ("team_observation", None, None),
    ]
    assert [item["player_name"] for item in result["items"]] == [
        "刘备主力一队",
        "刘备的截图队伍",
    ]
    assert all(item["observed_at"].endswith("Z") for item in result["items"])
    first, observed = result["items"]
    assert first["battle_id"] == "9007199254740993" and first["team_name"] is None
    assert [hero["position_no"] for hero in first["heroes"]] == [1, 2, 3]
    assert all(len(hero["skills"]) == 3 for hero in first["heroes"])
    assert first["heroes"][0]["hero_name"] == "参考武将"
    assert first["heroes"][0]["hero_level"] == 36
    # 出战兵种码优先于字典基础兵种（码 153=铁骑兵）。
    assert first["heroes"][0]["troop_code"] == "153"
    assert first["heroes"][0]["troop_type"] == "铁骑兵"
    assert first["heroes"][0]["troop_type_source"] == "battle"
    assert first["heroes"][0]["skills"][0] == {
        "slot_no": 1,
        "skill_ref": "200269",
        "skill_name": "参考战法",
        "skill_level": 10,
        "slot_status": "configured",
    }
    assert observed["team_name"] == "截图一队"
    assert observed["heroes"][0] == {
        "position_no": 2,
        "position_status": None,
        "hero_ref": None,
        "hero_name": "截图武将",
        "hero_level": None,
        "troop_code": None,
        "troop_type": None,
        "troop_type_source": None,
        "redness": None,
        "skills": [
            {
                "slot_no": 2,
                "skill_ref": None,
                "skill_name": "截图战法",
                "skill_level": 0,
                "slot_status": "configured",
            }
        ],
    }

    substring = (await api.get("/api/player-teams", params={"player_name": "主力"})).json()
    assert substring["total"] == 1
    assert substring["items"][0]["player_name"] == "刘备主力一队"

    escaped = (await api.get("/api/player-teams", params={"player_name": "张_三队"})).json()
    assert escaped["total"] == 1
    assert escaped["items"][0]["player_name"] == "张_三队"
    assert escaped["items"][0]["side_code"] is None

    npc = (await api.get("/api/player-teams", params={"player_name": "开荒"})).json()
    assert npc["total"] == 0 and npc["items"] == []

    page_two = (
        await api.get(
            "/api/player-teams", params={"player_name": "刘备", "page_size": 1, "page": 2}
        )
    ).json()
    assert page_two["total"] == 2
    assert page_two["items"][0]["player_name"] == "刘备的截图队伍"

    empty_season = (await api.get("/api/player-teams", params={"player_name": "不存在"})).json()
    assert empty_season["total"] == 0 and empty_season["items"] == []


async def test_player_teams_dedupes_identical_team_configurations(
    api: AsyncClient, db: Database
) -> None:
    season_id = await create_season(api)
    latest, older, oldest = 9007199254740993, 9007199254740995, 9007199254740997
    attack_sides: list[int] = []
    for identifier, offset in ((latest, 3), (older, 2), (oldest, 1)):
        seed_battle(db, season_id, identifier=identifier)
        with db.transaction() as session:
            session.execute(
                t.battle.update()
                .where(t.battle.c.id == identifier)
                .values(last_seen_at=now() + timedelta(hours=offset))
            )
            session.execute(
                t.battle_side.update()
                .where(
                    t.battle_side.c.battle_id == identifier,
                    t.battle_side.c.side_code == "attack",
                )
                .values(player_name="赵云一队")
            )
            session.execute(
                t.battle_side.insert().values(
                    battle_id=identifier, side_code="defend", player_name="赵云一队"
                )
            )
            attack_sides.append(
                session.scalar(
                    select(t.battle_side.c.id).where(
                        t.battle_side.c.battle_id == identifier,
                        t.battle_side.c.side_code == "attack",
                    )
                )
            )
    for side_id in attack_sides:
        fill_side_lineup(db, side_id)
    sync_player_teams(db, season_id, latest, older, oldest)
    # 旧两场等级不同：等级变化不构成另一支队伍，仍应合并
    with db.transaction() as session:
        session.execute(
            t.battle_skill.update()
            .where(
                t.battle_skill.c.battle_hero_id.in_(
                    select(t.battle_hero.c.id).where(
                        t.battle_hero.c.battle_side_id.in_(
                            select(t.battle_side.c.id).where(
                                t.battle_side.c.battle_id.in_([older, oldest]),
                                t.battle_side.c.side_code == "attack",
                            )
                        )
                    )
                )
            )
            .values(skill_level=8)
        )
    saved = await api.post(
        "/api/team-observations",
        json={
            "image_sha256": "ee" * 32,
            "ocr_version": "windows-ocr-zh-hans-1",
            "confirm": True,
            "season_id": season_id,
            "submission_id": str(uuid4()),
            "player_name": "赵云一队",
            "team_name": "截图队",
            "heroes": [
                {
                    "position": 1,
                    "name": "截图武将",
                    "skills": [{"slot": 1, "name": "截图战法", "level": 5}],
                }
            ],
        },
    )
    assert saved.status_code == 201, saved.text

    result = (await api.get("/api/player-teams", params={"player_name": "赵云"})).json()
    # 三场相同的满槽阵容合并为队伍库 1 条（保留最新来源战报）；无名武将的守方不构成主力，不返回。
    assert result["total"] == 2
    library = [item for item in result["items"] if item["source"] == "battle"]
    assert len(library) == 1
    assert library[0]["battle_id"] == str(latest)
    assert library[0]["heroes"][0]["skills"][0]["skill_level"] == 10
    observed = [item for item in result["items"] if item["source"] == "team_observation"]
    assert len(observed) == 1 and observed[0]["team_name"] == "截图队"


async def test_player_team_alliance_filter_and_chinese_export(
    api: AsyncClient, db: Database
) -> None:
    season_id = await create_season(api)
    for reference_type, external_id, display_name in (
        ("hero", "100794", "参考武将"),
        ("skill", "200269", "参考战法"),
    ):
        created = await api.post(
            "/api/references",
            json={
                "reference_type": reference_type,
                "external_id": external_id,
                "display_name": display_name,
                "source": "合成测试",
                "status": "active",
            },
        )
        assert created.status_code == 201, created.text
    attack_sides: list[int] = []
    defend_sides: list[int] = []
    for identifier, player, alliance in (
        (9007199254740993, "刘备一队", "益州盟"),
        (9007199254740995, "关羽一队", "益州盟"),
        (9007199254740997, "赵云一队", "荆州盟"),
    ):
        seed_battle(db, season_id, identifier=identifier)
        with db.transaction() as session:
            session.execute(
                t.battle.update()
                .where(t.battle.c.id == identifier)
                .values(last_seen_at=now() + timedelta(hours=1))
            )
            session.execute(
                t.battle_side.update()
                .where(
                    t.battle_side.c.battle_id == identifier,
                    t.battle_side.c.side_code == "attack",
                )
                .values(player_name=player, alliance_name=alliance)
            )
            defend_sides.append(
                session.connection()
                .execute(
                    t.battle_side.insert().values(
                        battle_id=identifier,
                        side_code="defend",
                        player_name="守军张辽",
                        alliance_name="荆州盟",
                    )
                )
                .inserted_primary_key[0]
            )
            attack_sides.append(
                session.scalar(
                    select(t.battle_side.c.id).where(
                        t.battle_side.c.battle_id == identifier,
                        t.battle_side.c.side_code == "attack",
                    )
                )
            )
    for side_id in attack_sides + defend_sides:
        fill_side_lineup(db, side_id)
    sync_player_teams(db, season_id, 9007199254740993, 9007199254740995, 9007199254740997)

    listing = (await api.get("/api/player-teams/alliances")).json()
    assert [
        (item["alliance_name"], item["team_count"], item["player_count"])
        for item in listing["items"]
    ] == [("益州盟", 2, 2), ("荆州盟", 2, 2)]
    assert listing["season"]["id"] == season_id

    result = (await api.get("/api/player-teams", params={"alliance_name": "益州盟"})).json()
    assert result["total"] == 2
    assert {item["player_name"] for item in result["items"]} == {"刘备一队", "关羽一队"}
    assert all(item["alliance_name"] == "益州盟" for item in result["items"])

    combined = (
        await api.get(
            "/api/player-teams", params={"alliance_name": "荆州盟", "player_name": "赵云"}
        )
    ).json()
    assert combined["total"] == 1
    assert combined["items"][0]["player_name"] == "赵云一队"
    assert combined["items"][0]["alliance_name"] == "荆州盟"

    response = await api.get("/api/exports/player_teams", params={"alliance_name": "益州盟"})
    assert response.status_code == 200, response.text
    workbook = load_workbook(io.BytesIO(response.content))
    rows = list(workbook["数据"].values)
    assert rows[0] == (
        "赛季",
        "玩家名称",
        "同盟",
        "武将名称",
        "武将等级",
        "兵种",
        "战法槽1",
        "战法槽2",
        "战法槽3",
    )
    assert len(rows) == 8  # 2 支队伍 × 3 武将 + 队伍间空行 + 表头
    # 同名玩家的行必须相邻（按玩家名称分组排序），队伍之间用空行隔开。
    assert [row[1] for row in rows[1:4]] == ["关羽一队"] * 3
    assert all(value is None for value in rows[4])
    assert [row[1] for row in rows[5:8]] == ["刘备一队"] * 3
    team_rows = rows[1:4] + rows[5:8]
    assert all(row[2] == "益州盟" for row in team_rows)
    assert {row[3] for row in team_rows} == {"参考武将", "ID 888882", "ID 888883"}
    # 兵种来自出战兵种码解码：seed 武将 153→铁骑兵，补位武将无兵种码。
    assert [row[5] for row in rows[1:4]] == ["铁骑兵", None, None]
    assert [row[5] for row in rows[5:8]] == ["铁骑兵", None, None]
    assert all(row[6] == "参考战法 10级" for row in team_rows)
    assert not any(cell.data_type == "f" for sheet in workbook for row in sheet for cell in row)

    # 不带筛选导出全部同盟：4 支队伍 × 3 武将 + 3 个空行 + 表头。
    all_export = await api.get("/api/exports/player_teams")
    assert all_export.status_code == 200, all_export.text
    all_workbook = load_workbook(io.BytesIO(all_export.content))
    all_rows = list(all_workbook["数据"].values)
    assert len(all_rows) == 16
    assert [row[2] for row in all_rows[1:4]] == ["益州盟"] * 3
    assert [row[2] for row in all_rows[5:8]] == ["益州盟"] * 3
    assert [row[2] for row in all_rows[9:12]] == ["荆州盟"] * 3
    assert [row[2] for row in all_rows[13:16]] == ["荆州盟"] * 3


async def test_battle_configuration_links_snapshot_and_only_fills_verified_fields(
    api: AsyncClient, db: Database
) -> None:
    season_id = await create_season(api)
    battle = seed_battle(db, season_id)
    with db.transaction() as session:
        session.execute(t.battle_side.update().values(player_name=None))
        session.execute(t.battle_hero.update().values(raw_fields={"values": ["100794", "36"]}))
        defense = (
            session.connection()
            .execute(t.battle_side.insert().values(battle_id=int(battle), side_code="defend"))
            .inserted_primary_key[0]
        )
        session.execute(
            t.battle_hero.insert().values(battle_side_id=defense, position_no=1, hero_ref="100794")
        )
    detail = (await api.get(f"/api/battles/{battle}")).json()
    original = detail["sides"][0]["heroes"][0]
    other_side = detail["sides"][1]["heroes"][0]
    assert original["screenshot_configuration"] is None
    payload = {
        "side_code": "attack",
        "player_name": "核对昵称",
        "image_sha256": "ab" * 32,
        "ocr_version": "windows-ocr-zh-hans-1",
        "confirm": True,
        "heroes": [
            {
                "hero_id": original["id"],
                "hero_name": "核对武将",
                "position": "vanguard",
                "treasure_name": "核对宝物",
                "troop_type": "核对兵种",
                "skill_1": "核对战法",
            }
        ],
    }
    endpoint = f"/api/battles/{battle}/screenshot-configuration"
    foreign = await api.post(
        endpoint,
        json={
            **payload,
            "heroes": [{**payload["heroes"][0], "hero_id": other_side["id"]}],
        },
    )
    assert foreign.status_code == 409
    assert foreign.json()["error"]["code"] == "battle_hero_mismatch"
    assert (await api.get(f"/api/battles/{battle}")).json()["sides"][0]["player_name"] is None

    saved = await api.post(endpoint, json=payload)
    assert saved.status_code == 200, saved.text
    side = saved.json()["sides"][0]
    hero = side["heroes"][0]
    assert side["player_name"] == "核对昵称" and side["player_ref"] is None
    assert hero["hero_name"] == "核对武将" and hero["hero_ref"] == original["hero_ref"]
    assert hero["skills"][0]["skill_name"] == "核对战法"
    assert hero["skills"][0]["skill_ref"] == "200269"
    assert hero["position_no"] == original["position_no"]
    assert hero["screenshot_configuration"]["position"] == "vanguard"
    assert hero["screenshot_configuration"]["treasure_name"] == "核对宝物"
    assert hero["screenshot_configuration"]["troop_type"] == "核对兵种"
    # 截图补录优先于出战兵种码解码（seed 该武将带 troop_code=153）。
    assert hero["troop_type"] == "核对兵种"
    assert hero["troop_type_source"] == "screenshot"
    assert len(hero["screenshot_configuration"]["sources"]) == 1
    duplicate = await api.post(endpoint, json=payload)
    assert duplicate.json()["sides"][0]["heroes"][0] == hero
    conflict = await api.post(
        endpoint,
        json={
            **payload,
            "heroes": [{**payload["heroes"][0], "troop_type": "不同兵种"}],
        },
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["details"]["field"] == "troop_type"
    summary = (await api.get("/api/battles")).json()["items"][0]
    summary_hero = summary["attack_summary"]["heroes"][0]
    assert summary_hero == {key: hero[key] for key in summary_hero}
    assert summary_hero["skills"] == hero["skills"]
    assert summary_hero["screenshot_configuration"] == hero["screenshot_configuration"]
    assert summary["attack_summary"]["player_name"] == "核对昵称"
    defense_hero = summary["defend_summary"]["heroes"][0]
    assert defense_hero["hero_ref"] == "100794"
    assert defense_hero["hero_name"] is None
    assert defense_hero["hero_level"] is None
    assert defense_hero["screenshot_configuration"] is None
    assert defense_hero["skills"] == []
    with db.transaction() as session:
        raw = session.scalar(
            select(t.battle_hero.c.raw_fields).where(t.battle_hero.c.id == int(original["id"]))
        )
        assert raw["values"] == ["100794", "36"]


def seed_battle(db: Database, season_id: str, *, identifier: int = 9007199254740993) -> str:
    moment = now()
    with db.transaction() as session:
        session.execute(
            t.battle.insert().values(
                id=identifier,
                season_id=int(season_id),
                identity_scope_key=f"synthetic:test:{identifier}",
                battle_key="003104194",
                identity_status="verified",
                configuration_status="complete",
                first_seen_at=moment,
                last_seen_at=moment,
            )
        )
        side = (
            session.connection()
            .execute(
                t.battle_side.insert().values(
                    battle_id=identifier,
                    side_code="attack",
                    player_name='=HYPERLINK("https://example.invalid")',
                )
            )
            .inserted_primary_key[0]
        )
        hero = (
            session.connection()
            .execute(
                t.battle_hero.insert().values(
                    battle_side_id=side,
                    position_no=1,
                    original_index=2,
                    hero_ref="100794",
                    hero_level=36,
                    troop_code="153",
                    position_status="confirmed",
                )
            )
            .inserted_primary_key[0]
        )
        session.execute(
            t.battle_skill.insert().values(
                battle_hero_id=hero,
                slot_no=1,
                skill_ref="200269",
                skill_level=10,
                slot_status="configured",
            )
        )
        session.execute(
            t.battle_stat.insert().values(
                battle_hero_id=hero,
                stat_key="200269",
                skill_ref="200269",
                activation_count=61,
                damage_amount=9490,
                rescue_amount=None,
                stat_status="partial",
            )
        )
        capture_id = (
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=int(season_id),
                    source_type="offline",
                    status="stopped",
                    started_at=moment,
                )
            )
            .inserted_primary_key[0]
        )
        message_id = (
            session.connection()
            .execute(
                t.source_message.insert().values(
                    season_id=int(season_id),
                    capture_session_id=capture_id,
                    direction="server_to_client",
                    connection_key="synthetic",
                    captured_at=moment,
                    payload_sha256=b"x" * 32,
                    payload_length=7,
                    first_seen_at=moment,
                    last_seen_at=moment,
                    raw_payload=b"secret!",
                    parse_status="parsed",
                )
            )
            .inserted_primary_key[0]
        )
        session.execute(
            t.battle_source_message.insert().values(
                battle_id=identifier, source_message_id=message_id, relation_type="configuration"
            )
        )
    return str(identifier)


def fill_side_lineup(db: Database, side_id: int) -> None:
    """补满一个 side 的 3 武将 × 3 战法槽；已存在的武将只补缺失的战法槽。"""
    with db.transaction() as session:
        heroes = {
            row["position_no"]: row["id"]
            for row in session.execute(
                select(t.battle_hero.c.id, t.battle_hero.c.position_no).where(
                    t.battle_hero.c.battle_side_id == side_id
                )
            ).mappings()
        }
        for position in range(1, 4):
            hero_id = heroes.get(position)
            if hero_id is None:
                hero_id = (
                    session.connection()
                    .execute(
                        t.battle_hero.insert().values(
                            battle_side_id=side_id,
                            position_no=position,
                            original_index=position - 1,
                            hero_ref=f"88888{position}",
                            hero_level=30,
                            position_status="unknown",
                        )
                    )
                    .inserted_primary_key[0]
                )
            slots = set(
                session.scalars(
                    select(t.battle_skill.c.slot_no).where(
                        t.battle_skill.c.battle_hero_id == hero_id
                    )
                )
            )
            for slot in range(1, 4):
                if slot not in slots:
                    session.execute(
                        t.battle_skill.insert().values(
                            battle_hero_id=hero_id,
                            slot_no=slot,
                            skill_ref="200269",
                            skill_level=10,
                            slot_status="configured",
                        )
                    )


def sync_player_teams(db: Database, season_id: str, *battle_ids: int) -> None:
    """对已 seed 的战报快照执行队伍库同步（与 ingest 共用同一私有路径）。"""
    ingestor = BattleIngestor(db, EventBus())
    with db.transaction() as session:
        for battle_id in battle_ids:
            ingestor._sync_player_teams(session, battle_id, int(season_id), now())


SideLineup = list[tuple[int, str, list[tuple[int, str]]]]


def lineup_x(skill_ref: str = "200269") -> SideLineup:
    return [
        (position, f"88888{position}", [(slot, skill_ref) for slot in (1, 2, 3)])
        for position in (1, 2, 3)
    ]


def lineup_variant() -> SideLineup:
    # 阵容X 的战法变化版本：位置1槽2 换 200270。
    return [(1, "888881", [(1, "200269"), (2, "200270"), (3, "200269")])] + lineup_x()[1:]


def lineup_y() -> SideLineup:
    return [(1, "999991", [(slot, "200269") for slot in (1, 2, 3)])] + lineup_x()[1:]


def lineup_z() -> SideLineup:
    return [(1, "999992", [(slot, "200269") for slot in (1, 2, 3)])] + lineup_x()[1:]


def seed_lineup_battle(
    db: Database,
    season_id: str,
    identifier: int,
    battle_key: str,
    result_raw: int | None,
    sides: list[tuple[str, str | None, SideLineup]],
) -> None:
    """按给定阵容 seed 一场双方满槽战斗，供阵容胜率统计测试使用。"""
    moment = now()
    with db.transaction() as session:
        session.execute(
            t.battle.insert().values(
                id=identifier,
                season_id=int(season_id),
                identity_scope_key=f"synthetic:lineup:{identifier}",
                battle_key=battle_key,
                identity_status="verified",
                configuration_status="complete",
                result_raw=result_raw,
                result_code=(
                    RESULT_CODES.get(result_raw, "unknown") if result_raw is not None else "unknown"
                ),
                first_seen_at=moment,
                last_seen_at=moment,
            )
        )
        for side_code, player_name, heroes in sides:
            side_id = (
                session.connection()
                .execute(
                    t.battle_side.insert().values(
                        battle_id=identifier, side_code=side_code, player_name=player_name
                    )
                )
                .inserted_primary_key[0]
            )
            for position_no, hero_ref, skills in heroes:
                hero_id = (
                    session.connection()
                    .execute(
                        t.battle_hero.insert().values(
                            battle_side_id=side_id,
                            position_no=position_no,
                            original_index=position_no - 1,
                            hero_ref=hero_ref,
                            hero_level=30,
                            position_status="confirmed",
                        )
                    )
                    .inserted_primary_key[0]
                )
                for slot_no, skill_ref in skills:
                    session.execute(
                        t.battle_skill.insert().values(
                            battle_hero_id=hero_id,
                            slot_no=slot_no,
                            skill_ref=skill_ref,
                            skill_level=10,
                            slot_status="configured",
                        )
                    )


@pytest.mark.skipif(os.environ.get("STZB_TEST_BROWSER") != "1", reason="浏览器集成需显式启用")
async def test_frontend_browser_with_mysql(
    api: AsyncClient, db: Database, mysql_url: str, tmp_path: Path
) -> None:
    """仅对隔离 MySQL 夹具执行浏览器写入和清理，不接触本机业务库。"""
    identifier = await create_season(api)
    seed_battle(db, identifier)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = dict(os.environ)
    env.update(
        STZB_DATABASE_URL=mysql_url,
        STZB_MIGRATION_DATABASE_URL="",
        STZB_PORT=str(port),
        STZB_DATA_DIR=str(tmp_path / "browser-data"),
        STZB_E2E_BASE_URL=f"http://127.0.0.1:{port}",
    )
    node = shutil.which("node")
    assert node, "浏览器集成测试需要 Node.js"
    with tempfile.TemporaryFile() as server_log:
        process = subprocess.Popen(
            [sys.executable, "-m", "stzb"],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=server_log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            async with AsyncClient(base_url=env["STZB_E2E_BASE_URL"]) as client:
                for _ in range(100):
                    try:
                        if (await client.get("/health")).status_code == 200:
                            break
                    except (ConnectError, ConnectTimeout):
                        pass
                    await asyncio.sleep(0.1)
                else:
                    pytest.fail("浏览器测试服务未启动")
            result = await asyncio.to_thread(
                subprocess.run,
                [node, "node_modules/@playwright/test/cli.js", "test", "--grep", "@mysql"],
                cwd=PROJECT_ROOT / "web",
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
            )
            assert result.returncode == 0, result.stdout + result.stderr
        finally:
            process.terminate()
            process.wait(timeout=10)


async def wait_cleanup(api: AsyncClient, season_id: str) -> dict | None:
    for _ in range(100):
        items = (await api.get("/api/seasons")).json()["items"]
        row = next((item for item in items if item["id"] == season_id), None)
        if row is None or row["status"] in ("closed", "cleanup_failed"):
            return row
        await asyncio.sleep(0.02)
    pytest.fail("清理任务未结束")


async def test_season_creation_is_atomic_under_concurrent_requests(api: AsyncClient) -> None:
    assert (await api.get("/api/seasons/current")).json() == {"season": None}
    results = await asyncio.gather(
        *(api.post("/api/seasons", json={"display_name": "并发测试"}) for _ in range(2))
    )
    assert sorted(response.status_code for response in results) == [201, 201]
    listing = (await api.get("/api/seasons")).json()["items"]
    assert [item["seq"] for item in listing] == [2, 1]
    assert [item["is_current"] for item in listing] == [False, True]
    current = (await api.get("/api/seasons/current")).json()["season"]
    assert isinstance(current["id"], str)
    assert current["created_at"].endswith("Z")
    assert current["seq"] == 1


async def test_season_select_switch_and_cross_season_isolation(
    api: AsyncClient, db: Database
) -> None:
    first = await create_season(api)
    conflict = await api.post(
        "/api/seasons",
        json={"server_key": "test-server", "season_key": "test-season", "display_name": "重复标识"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "season_key_conflict"
    second = await api.post("/api/seasons", json={"display_name": "第二赛季"})
    assert second.status_code == 201
    assert second.json()["seq"] == 2
    assert second.json()["is_current"] is False
    second_id = second.json()["id"]
    listing = (await api.get("/api/seasons")).json()["items"]
    assert [item["seq"] for item in listing] == [2, 1]

    seed_battle(db, first)
    page = (await api.get("/api/battles")).json()
    assert page["total"] == 1
    assert page["season"]["seq"] == 1
    assert page["items"][0]["season_seq"] == 1

    selected = await api.post(f"/api/seasons/{second_id}/select")
    assert selected.status_code == 200
    assert selected.json()["is_current"] is True
    # 切换后检索严格限定新赛季，看不到旧赛季战报。
    isolated = (await api.get("/api/battles")).json()
    assert isolated["total"] == 0
    assert isolated["season"]["seq"] == 2
    assert (await api.post(f"/api/seasons/{second_id}/select")).status_code == 200

    # 非当前赛季不允许启动采集。
    settings = api.test_settings
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    packet = b"\xff" * 6 + b"\x00" * 6 + b"\x08\x00" + b"\x45\x00\x00\x14" + b"\x00" * 16
    (settings.data_dir / "synthetic.pcap").write_bytes(
        struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        + struct.pack("<IIII", 1700000000, 0, len(packet), len(packet))
        + packet
    )
    blocked = await api.post(
        "/api/capture/start",
        json={"season_id": first, "source_type": "offline", "input_ref": "synthetic.pcap"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "season_state_conflict"

    # 存在运行中的采集会话时禁止切换当前赛季。
    with db.transaction() as session:
        session.execute(
            t.capture_session.insert().values(
                season_id=int(second_id), source_type="offline", status="running", started_at=now()
            )
        )
    busy = await api.post(f"/api/seasons/{first}/select")
    assert busy.status_code == 409
    assert busy.json()["error"]["code"] == "capture_already_running"
    with db.transaction() as session:
        session.execute(
            t.capture_session.update()
            .where(t.capture_session.c.status == "running")
            .values(status="stopped", ended_at=now())
        )

    # 关闭当前赛季后，当前赛季回退到最新的进行中赛季。
    assert (
        await api.post(f"/api/seasons/{second_id}/close", json={"confirm": True})
    ).status_code == 202
    closed = await wait_cleanup(api, second_id)
    assert closed is not None and closed["status"] == "closed"
    assert (await api.post(f"/api/seasons/{second_id}/select")).status_code == 409
    fallback = (await api.get("/api/seasons/current")).json()["season"]
    assert fallback is not None and fallback["id"] == first
    assert (await api.get("/api/battles")).json()["total"] == 1


async def test_references_create_update_and_conflict(api: AsyncClient) -> None:
    data = dict(
        reference_type="hero",
        external_id="00100",
        display_name="测试武将",
        source="synthetic",
        source_version="v1",
        status="active",
    )
    response = await api.post("/api/references", json=data)
    assert response.status_code == 201
    identifier = response.json()["id"]
    assert (await api.post("/api/references", json=data)).status_code == 409
    updated = await api.patch(f"/api/references/{identifier}", json={"display_name": "更正名称"})
    assert updated.status_code == 200
    assert updated.json()["source"] == "synthetic"
    assert updated.json()["metadata"]["_history"][0]["display_name"] == "测试武将"
    new_version = await api.patch(f"/api/references/{identifier}", json={"source_version": "v2"})
    assert new_version.json()["id"] != identifier
    listing = await api.get("/api/references", params={"external_id": "00100", "page_size": 1})
    assert listing.json()["total"] == 2
    assert len(listing.json()["items"]) == 1


async def test_reference_bulk_import(api: AsyncClient) -> None:
    payload = dict(
        source="synthetic-dict",
        source_version="2026.11",
        items=[
            {"reference_type": "hero", "external_id": "130498", "display_name": "测试武将甲"},
            {"reference_type": "hero", "external_id": "130794", "display_name": "测试武将乙"},
            {"reference_type": "skill", "external_id": "200992", "display_name": "测试战法"},
        ],
    )
    response = await api.post("/api/references/import", json=payload)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "total": 3,
        "inserted": 3,
        "reactivated": 0,
        "skipped_duplicate": 0,
        "skipped_conflict": 0,
        "conflicts": [],
    }

    again = await api.post("/api/references/import", json=payload)
    assert again.json()["skipped_duplicate"] == 3

    batch_duplicate = await api.post(
        "/api/references/import",
        json={
            "source": "synthetic-dict",
            "source_version": "2026.11",
            "items": [
                {
                    "reference_type": "hero",
                    "external_id": "131111",
                    "display_name": "批内重复",
                },
                {
                    "reference_type": "hero",
                    "external_id": "131111",
                    "display_name": "批内重复",
                },
            ],
        },
    )
    assert batch_duplicate.json()["inserted"] == 1
    assert batch_duplicate.json()["skipped_duplicate"] == 1

    conflict = await api.post(
        "/api/references/import",
        json={
            **payload,
            "items": [{"reference_type": "hero", "external_id": "130498", "display_name": "另名"}],
        },
    )
    assert conflict.json()["skipped_conflict"] == 1
    assert conflict.json()["conflicts"][0]["existing_name"] == "测试武将甲"

    listing = await api.get("/api/references", params={"external_id": "130794", "page_size": 1})
    row_id = listing.json()["items"][0]["id"]
    deprecated = await api.patch(f"/api/references/{row_id}", json={"status": "deprecated"})
    assert deprecated.status_code == 200
    reactivated = await api.post("/api/references/import", json=payload)
    assert reactivated.json()["reactivated"] == 1

    same_version_conflict = await api.post(
        "/api/references/import",
        json={
            **payload,
            "items": [{"reference_type": "hero", "external_id": "130771", "display_name": "新名"}],
        },
    )
    assert same_version_conflict.json()["inserted"] == 1
    blocked = await api.post(
        "/api/references/import",
        json={
            "source": "synthetic-dict",
            "source_version": "2026.11",
            "items": [{"reference_type": "hero", "external_id": "130771", "display_name": "异名"}],
        },
    )
    assert blocked.json()["skipped_conflict"] == 1


async def test_battle_filters_detail_unknown_and_source_privacy(
    api: AsyncClient, db: Database
) -> None:
    season = await create_season(api)
    identifier = seed_battle(db, season)
    for query in ({"battle_key": "0031"}, {"hero_ref": "100794"}, {"skill_ref": "200269"}):
        response = await api.get("/api/battles", params=query)
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1
        assert response.json()["items"][0]["id"] == identifier
    assert (await api.get("/api/battles?hero_ref=unknown")).json()["total"] == 0
    detail = (await api.get(f"/api/battles/{identifier}")).json()
    hero = detail["sides"][0]["heroes"][0]
    assert hero["original_index"] == 2
    assert hero["hero_name"] is None
    assert hero["stats"][0]["rescue_amount"] is None
    assert hero["stats"][0]["damage_amount"] == 9490
    sources = await api.get(f"/api/battles/{identifier}/sources")
    assert "raw_payload" not in sources.text
    assert "secret!" not in sources.text
    assert (await api.get("/api/battles/1")).status_code == 404


async def test_battle_npc_side_flag_and_has_npc_filter(api: AsyncClient, db: Database) -> None:
    season_id = await create_season(api)
    seed_battle(db, season_id, identifier=9007199254740993)
    seed_battle(db, season_id, identifier=9007199254740995)
    seed_battle(db, season_id, identifier=9007199254740997)
    with db.transaction() as session:
        session.execute(
            t.battle_side.insert().values(
                battle_id=9007199254740993, side_code="defend", player_name="张_三队"
            )
        )
        session.execute(
            t.battle_side.insert().values(
                battle_id=9007199254740997, side_code="defend", player_name=None
            )
        )
    listing = (await api.get("/api/battles")).json()
    summaries = {item["id"]: item for item in listing["items"]}
    pvp = summaries["9007199254740993"]
    assert pvp["attack_summary"]["is_npc"] is False and pvp["defend_summary"]["is_npc"] is False
    # 只有单侧已命名（缺守方 side 行）的战报两侧都不标记守军。
    partial = summaries["9007199254740995"]
    assert (
        partial["attack_summary"]["is_npc"] is False
        and partial["defend_summary"]["is_npc"] is False
    )
    assert partial["defend_summary"]["hero_count"] is None
    npc = summaries["9007199254740997"]
    assert npc["attack_summary"]["is_npc"] is False and npc["defend_summary"]["is_npc"] is True
    detail = (await api.get("/api/battles/9007199254740997")).json()
    assert {side["side_code"]: side["is_npc"] for side in detail["sides"]} == {
        "attack": False,
        "defend": True,
    }
    pvp_only = (await api.get("/api/battles", params={"has_npc": False})).json()
    assert [item["id"] for item in pvp_only["items"]] == ["9007199254740993"]
    npc_only = (await api.get("/api/battles", params={"has_npc": True})).json()
    assert [item["id"] for item in npc_only["items"]] == ["9007199254740997"]
    assert (await api.get("/api/battles", params={"has_npc": False, "page_size": 100})).json()[
        "total"
    ] == 1


async def test_xlsx_uses_all_filtered_rows_and_formula_text(api: AsyncClient, db: Database) -> None:
    season = await create_season(api)
    seed_battle(db, season)
    seed_battle(db, season, identifier=9007199254740994)
    response = await api.get("/api/exports/battles?page_size=1&hero_ref=100794")
    assert response.status_code == 200, response.text
    workbook = load_workbook(io.BytesIO(response.content))
    assert "统计说明" in workbook.sheetnames
    assert workbook["数据"].max_row == 3
    assert not any(cell.data_type == "f" for sheet in workbook for row in sheet for cell in row)
    assert "=HYPERLINK" in str(list(workbook["数据"].values))
    assert (await api.get("/api/exports/rankings")).status_code == 422


async def test_siege_attendance_never_invents_absence(api: AsyncClient, db: Database) -> None:
    season = await create_season(api)
    moment = now()
    with db.transaction() as session:
        event_id = (
            session.connection()
            .execute(
                t.siege_event.insert().values(
                    season_id=int(season),
                    identity_scope_key="synthetic",
                    event_key="e1",
                    first_seen_at=moment,
                    last_seen_at=moment,
                    coverage_status="partial",
                )
            )
            .inserted_primary_key[0]
        )
        roster_id = (
            session.connection()
            .execute(
                t.roster_snapshot.insert().values(
                    season_id=int(season),
                    identity_scope_key="synthetic",
                    captured_at=moment,
                    completeness_status="partial",
                )
            )
            .inserted_primary_key[0]
        )
        for ref in ("p1", "p2"):
            session.execute(
                t.roster_member.insert().values(
                    roster_snapshot_id=roster_id, member_key=ref, member_ref=ref
                )
            )
        session.execute(
            t.siege_participation.insert().values(
                siege_event_id=event_id,
                observation_key="o1",
                participant_ref="p1",
                participation_status="observed",
                observed_at=moment,
            )
        )
    response = await api.get(f"/api/sieges/{event_id}/attendance")
    assert response.status_code == 200, response.text
    assert [row["attendance_status"] for row in response.json()["members"]] == [
        "present",
        "unknown",
    ]
    assert response.json()["attendance_rate"] is None
    assert (await api.get("/api/rankings")).json()["status"] == "unavailable"
    assert (await api.get(f"/api/sieges/{event_id}")).json()["coverage"][
        "observed_team_count"
    ] is None


async def test_cleanup_failure_is_visible_retryable_and_preserves_dictionary(
    api: AsyncClient, db: Database, tmp_path: Path
) -> None:
    season = await create_season(api)
    seed_battle(db, season)
    outside = tmp_path / "must-not-delete.txt"
    outside.write_text("fixture", encoding="utf-8")
    with db.transaction() as session:
        artifact = (
            session.connection()
            .execute(
                t.managed_artifact.insert().values(
                    season_id=int(season),
                    artifact_type="diagnostic",
                    file_path=str(outside),
                    status="ready",
                )
            )
            .inserted_primary_key[0]
        )
    assert (
        await api.post(f"/api/seasons/{season}/close", json={"confirm": True})
    ).status_code == 202
    failed = await wait_cleanup(api, season)
    assert failed is not None and failed["status"] == "cleanup_failed"
    assert failed["cleanup"]["failed_artifact_ids"] == [str(artifact)]
    assert outside.exists()
    # 清理失败不阻塞创建新赛季，但当前赛季仍指向失败赛季。
    assert (await api.post("/api/seasons", json={"display_name": "不允许"})).status_code == 201
    current = (await api.get("/api/seasons/current")).json()["season"]
    assert current is not None and current["status"] == "cleanup_failed"
    with db.transaction() as session:
        session.execute(
            t.managed_artifact.update()
            .where(t.managed_artifact.c.id == artifact)
            .values(file_path="missing-managed-file.txt")
        )
        session.execute(
            t.reference_data.insert().values(
                reference_type="hero", external_id="1", display_name="公共字典", source="synthetic"
            )
        )
    assert (
        await api.post(f"/api/seasons/{season}/close", json={"confirm": True})
    ).status_code == 202
    closed = await wait_cleanup(api, season)
    assert closed is not None and closed["status"] == "closed"
    # 当前赛季回退到最新的进行中赛季。
    fallback = (await api.get("/api/seasons/current")).json()["season"]
    assert fallback is not None and fallback["display_name"] == "不允许"
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.battle)) == 0
        assert session.scalar(select(func.count()).select_from(t.source_message)) == 0
        assert session.scalar(select(func.count()).select_from(t.reference_data)) == 1
    assert (await api.post("/api/seasons", json={"display_name": "新赛季"})).status_code == 201


async def test_cleanup_deletes_large_sets_in_batches_with_progress(
    api: AsyncClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    season = await create_season(api)
    battle_ids = [9007199254741000 + offset for offset in range(5)]
    for identifier in battle_ids:
        seed_battle(db, season, identifier=identifier)
    monkeypatch.setattr(Seasons, "CLEANUP_BATCH_SIZE", 2)
    seasons = api.test_app.state.services.seasons
    monkeypatch.setattr(seasons, "schedule", lambda _identifier: None)

    delete_battle_statements: list[str] = []

    def count_delete(connection, cursor, statement, parameters, context, executemany):
        table = statement.removeprefix("DELETE FROM ").split(" ", 1)[0]
        if table == "battle":
            delete_battle_statements.append(statement[:80])

    cleanup_database = api.test_app.state.database
    event.listen(cleanup_database.engine, "before_cursor_execute", count_delete)
    try:
        seasons.begin_close(season)
        seasons.clean(season)
    finally:
        event.remove(cleanup_database.engine, "before_cursor_execute", count_delete)

    assert len(delete_battle_statements) == 3, delete_battle_statements
    with db.transaction() as session:
        for table in (
            t.battle_stat,
            t.battle_skill,
            t.battle_hero,
            t.battle_side,
            t.battle_source_message,
            t.battle,
            t.source_message,
            t.capture_session,
        ):
            assert session.scalar(select(func.count()).select_from(table)) == 0
        row = session.execute(select(t.season).where(t.season.c.id == int(season))).mappings().one()
    assert row["status"] == "closed"
    assert row["cleanup_completed_at"] is not None
    progress = row["context_json"]["_cleanup"]["progress"]
    assert progress["completed_steps"] == progress["total_steps"]
    assert progress["current_step"] == "done"


async def test_offline_capture_counts_packets_without_fake_messages(api: AsyncClient) -> None:
    season = await create_season(api)
    settings = api.test_settings
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    packet = b"\xff" * 6 + b"\x00" * 6 + b"\x08\x00" + b"\x45\x00\x00\x14" + b"\x00" * 16
    capture = (
        struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
        + struct.pack("<IIII", 1700000000, 0, len(packet), len(packet))
        + packet
    )
    (settings.data_dir / "synthetic.pcap").write_bytes(capture)
    response = await api.post(
        "/api/capture/start",
        json={"season_id": season, "source_type": "offline", "input_ref": "synthetic.pcap"},
    )
    assert response.status_code == 201, response.text
    for _ in range(100):
        state = (await api.get("/api/status")).json()
        if state["capture"]["status"] in {"stopped", "error"}:
            break
        await asyncio.sleep(0.02)
    assert state["capture"]["status"] == "stopped"
    assert state["capture"]["packet_count"] == 1
    assert state["capture"]["last_message_at"] is None
    assert state["parser"]["version"] is None
    assert (await api.get("/api/battles")).json()["total"] == 0
    assert (
        await api.post(
            "/api/capture/start",
            json={"season_id": season, "source_type": "offline", "input_ref": "../escape.pcap"},
        )
    ).status_code == 400


async def test_realtime_capture_applies_filter_to_process_and_reports_active_rule(
    api: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实隔离数据库和子进程；替代 TShark 输出，不打开真实网卡。"""
    from stzb.capture.mumu import server_capture_filter

    season = await create_season(api)
    capture = api.test_app.state.services.capture
    monkeypatch.setattr(capture, "interfaces", lambda: {"items": [{"name": "synthetic"}]})
    original = subprocess.Popen
    rule = server_capture_filter("198.51.100.10", 10000)
    commands: list[list[str]] = []

    def launch(args: list[str], **kwargs: object) -> subprocess.Popen[str]:
        commands.append(args)
        assert "shell" not in kwargs
        # 空输入进程用于验证真实启动/结束状态；不能据此声称协议通过验收。
        return original([sys.executable, "-c", "pass"], **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    response = await api.post(
        "/api/capture/start",
        json={
            "season_id": season,
            "interface_name": "synthetic",
            "connection_filter": {"capture_filter": rule, "display_filter": "tcp"},
        },
    )
    assert response.status_code == 201, response.text
    assert commands[0][commands[0].index("-f") + 1] == rule
    assert commands[0][commands[0].index("-Y") + 1] == "tcp"
    for _ in range(100):
        state = capture.snapshot()
        if state["status"] in {"stopped", "error"}:
            break
        await asyncio.sleep(0.02)
    assert state["status"] == "stopped"
    assert state["packet_count"] == 0
    assert state["capture_filter"] == rule
    assert state["display_filter"] == "tcp"


@pytest.mark.parametrize("detail_first", [False, True])
def test_ingestion_is_idempotent_and_merges_configuration_detail(
    db: Database,
    detail_first: bool,
) -> None:
    moment = now()
    with db.transaction() as session:
        season_id = (
            session.connection()
            .execute(t.season.insert().values(display_name="ingestion", seq=1, is_current=True))
            .inserted_primary_key[0]
        )
        capture_id = (
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=season_id,
                    source_type="offline",
                    status="stopped",
                    started_at=moment,
                )
            )
            .inserted_primary_key[0]
        )
    ingestor = BattleIngestor(db, EventBus())
    configuration = {
        "battle_id": 3104194,
        "attack_all_hero_info": "100794,36,8448,8448,0;",
        "all_skill_info": "1,200269,10,0,0,0,0;",
    }
    config_payload = json.dumps(configuration, separators=(",", ":")).encode()
    config_message = IngestMessage(
        int(season_id),
        int(capture_id),
        "server_to_client",
        "tcp.stream:1",
        moment,
        DecodedFrame(config_payload, "decoded", configuration),
        source_context_key="verified:synthetic",
    )
    config_message = replace(config_message, captured_at=moment.replace(tzinfo=UTC))
    detail = {"battle_id": 3104194, "report": "4b1,[[200269,1,[1,2],[1,3]]]"}
    detail_payload = json.dumps(detail, separators=(",", ":")).encode()
    detail_message = replace(config_message, frame=DecodedFrame(detail_payload, "decoded", detail))
    first = ingestor.ingest(detail_message if detail_first else config_message)
    duplicate = ingestor.ingest(detail_message if detail_first else config_message)
    second = ingestor.ingest(config_message if detail_first else detail_message)
    assert first.battle_id is not None
    assert duplicate.duplicate_source
    assert second.battle_id == first.battle_id
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.battle)) == 1
        assert session.scalar(select(func.count()).select_from(t.source_message)) == 2
        assert (
            session.scalar(
                select(t.battle.c.configuration_status).where(t.battle.c.id == int(first.battle_id))
            )
            == "complete"
        )
        assert session.scalar(select(func.count()).select_from(t.battle_source_message)) == 3
        stats = session.execute(select(t.battle_stat)).mappings().one()
        assert (stats["activation_count"], stats["damage_amount"], stats["rescue_amount"]) == (
            1,
            2,
            3,
        )
        assert (
            session.scalar(
                select(t.source_message.c.seen_count).where(
                    t.source_message.c.id == int(first.source_message_id)
                )
            )
            == 2
        )
    # 后续冲突不能改写历史等级；来源与冲突证据仍可追溯。
    conflicting = {**configuration, "attack_all_hero_info": "100794,40;"}
    payload = json.dumps(conflicting).encode()
    conflict = ingestor.ingest(
        replace(config_message, frame=DecodedFrame(payload, "decoded", conflicting))
    )
    assert conflict.battle_status == "conflict"
    with db.transaction() as session:
        assert session.scalar(select(t.battle_hero.c.hero_level)) == 36
        assert session.scalar(select(t.battle.c.raw_summary_json))["conflicts"]
        session.execute(
            t.season.update().where(t.season.c.id == season_id).values(status="closing")
        )
    with pytest.raises(AppError) as rejected:
        ingestor.ingest(config_message)
    assert rejected.value.code == "season_state_conflict"


def _team_configuration(
    battle_key: int, attack_skill_ref: str, defend_skill_ref: str | None = None
) -> dict:
    """双方均命名的满槽主力配置：3 武将 × 3 战法，攻守可用不同战法引用。"""
    defend_skill_ref = defend_skill_ref or attack_skill_ref
    return {
        "battle_id": battle_key,
        "attack_name": "甲玩家",
        "attack_role_id": 101,
        "defend_name": "乙玩家",
        "defend_role_id": 102,
        "attack_all_hero_info": (
            "100794,36,8448,8448,0;100771,36,8448,8448,0;100474,36,8448,8448,0;"
        ),
        "defend_all_hero_info": (
            "102010,35,8448,8448,0;100148,35,8448,8448,0;102007,35,8448,8448,0;"
        ),
        "all_skill_info": ";".join(
            f"{position},{(attack_skill_ref if position <= 3 else defend_skill_ref)},10,"
            f"{(attack_skill_ref if position <= 3 else defend_skill_ref)},9,"
            f"{(attack_skill_ref if position <= 3 else defend_skill_ref)},8"
            for position in range(1, 7)
        )
        + ";",
    }


def test_ingestion_merges_player_teams_across_skill_changes(db: Database) -> None:
    moment = now()
    with db.transaction() as session:
        season_id = (
            session.connection()
            .execute(
                t.season.insert().values(display_name="player-team-library", seq=1, is_current=True)
            )
            .inserted_primary_key[0]
        )
        capture_id = (
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=season_id,
                    source_type="offline",
                    status="stopped",
                    started_at=moment,
                )
            )
            .inserted_primary_key[0]
        )
    ingestor = BattleIngestor(db, EventBus())

    def ingest(
        battle_key: int, attack_skill_ref: str, defend_skill_ref: str | None, offset_minutes: int
    ) -> IngestOutcome:
        configuration = _team_configuration(battle_key, attack_skill_ref, defend_skill_ref)
        payload = json.dumps(configuration, separators=(",", ":")).encode()
        return ingestor.ingest(
            IngestMessage(
                int(season_id),
                int(capture_id),
                "server_to_client",
                "tcp.stream:1",
                (moment + timedelta(minutes=offset_minutes)).replace(tzinfo=UTC),
                DecodedFrame(payload, "decoded", configuration),
                source_context_key="verified:synthetic",
            )
        )

    first = ingest(3104200, "200269", None, 0)
    assert first.source_parse_status == "parsed"
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.player_team)) == 2
        rows = (
            session.execute(select(t.player_team).order_by(t.player_team.c.identity_key))
            .mappings()
            .all()
        )
        assert [row["identity_key"] for row in rows] == ["ref:101", "ref:102"]
        assert [row["player_name"] for row in rows] == ["甲玩家", "乙玩家"]
        assert all(len(row["heroes"]) == 3 for row in rows)
        assert all(len(hero["skills"]) == 3 for row in rows for hero in row["heroes"])

    # 相同队伍出现在另一场战报：不新增记录，仅刷新观察时间与来源战报指针。
    repeat = ingest(3104201, "200269", None, 30)
    assert repeat.battle_id is not None and repeat.battle_id != first.battle_id
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.player_team)) == 2
        row = (
            session.execute(select(t.player_team).where(t.player_team.c.identity_key == "ref:101"))
            .mappings()
            .one()
        )
        assert str(row["battle_id"]) == repeat.battle_id

    # 战法变化：同一武将组合仍是同一支队伍，仅刷新阵容快照与观察时间。
    ingest(3104202, "200272", "200269", 60)
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.player_team)) == 2
        row = (
            session.execute(select(t.player_team).where(t.player_team.c.identity_key == "ref:101"))
            .mappings()
            .one()
        )
        skill_refs = {skill["skill_ref"] for hero in row["heroes"] for skill in hero["skills"]}
        assert skill_refs == {"200272"}


async def test_protocol_identity_merges_with_screenshot_and_flags_conflict(
    api: AsyncClient, db: Database
) -> None:
    season_id = await create_season(api)
    battle_id = seed_battle(db, season_id)
    moment = now()
    with db.transaction() as session:
        session.execute(t.battle_side.update().values(player_name=None))
        capture_id = (
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=int(season_id),
                    source_type="offline",
                    status="stopped",
                    started_at=moment,
                )
            )
            .inserted_primary_key[0]
        )
        session.execute(
            t.battle.update()
            .where(t.battle.c.id == int(battle_id))
            .values(identity_scope_key=f"capture:{capture_id}")
        )
    screenshot = {
        "image_sha256": "cd" * 32,
        "ocr_version": "windows-ocr-zh-hans-1",
        "confirm": True,
    }
    nicknames = f"/api/battles/{battle_id}/screenshot-nicknames"
    accepted = await api.post(nicknames, json={**screenshot, "attack": "核对昵称"})
    assert accepted.status_code == 200, accepted.text

    ingestor = BattleIngestor(db, EventBus())
    detail = {
        "battle_id": "003104194",
        "attack_name": "核对昵称",
        "attack_union_name": "协议联盟",
        "attack_role_id": "478d743r10525",
        "attack_unionid": "u998877",
        # 与截图不同的战法，避免触碰种子统计引发无关冲突。
        "report": "4b1,[[200999,1,[1,2],[1,3]]]",
    }
    payload = json.dumps(detail, separators=(",", ":")).encode()
    message = IngestMessage(
        int(season_id),
        int(capture_id),
        "server_to_client",
        "tcp.stream:3",
        moment.replace(tzinfo=UTC),
        DecodedFrame(payload, "decoded", detail),
    )
    outcome = ingestor.ingest(message)
    assert outcome.battle_id is not None
    assert outcome.battle_status != "conflict"

    battle_response = await api.get(f"/api/battles/{battle_id}")
    assert battle_response.status_code == 200
    attack = battle_response.json()["sides"][0]
    assert attack["side_code"] == "attack"
    assert (attack["player_name"], attack["alliance_name"]) == ("核对昵称", "协议联盟")
    assert (attack["player_ref"], attack["alliance_ref"]) == ("478d743r10525", "u998877")
    assert attack["screenshot_nickname"]["image_sha256"] == screenshot["image_sha256"]
    listing = (await api.get("/api/battles")).json()
    summary = listing["items"][0]["attack_summary"]
    assert (summary["player_name"], summary["alliance_name"]) == ("核对昵称", "协议联盟")

    with db.transaction() as session:
        stamp = session.scalar(select(t.battle_side.c.raw_fields))["_protocol_identity"]
        assert stamp["player_name"] == "核对昵称"
        assert stamp["parser_version"] == PARSER_VERSION

    conflicting = {**detail, "attack_name": "另一个名字"}
    conflict_payload = json.dumps(conflicting, separators=(",", ":")).encode()
    conflict = ingestor.ingest(
        replace(message, frame=DecodedFrame(conflict_payload, "decoded", conflicting))
    )
    assert conflict.battle_status == "conflict"
    detail_after = (await api.get(f"/api/battles/{battle_id}")).json()
    assert detail_after["configuration_status"] == "conflict"
    assert detail_after["sides"][0]["player_name"] == "核对昵称"


def test_ingestion_creates_side_rows_for_identity_only_details(db: Database) -> None:
    moment = now()
    with db.transaction() as session:
        season_id = (
            session.connection()
            .execute(
                t.season.insert().values(display_name="identity-detail", seq=1, is_current=True)
            )
            .inserted_primary_key[0]
        )
        capture_id = (
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=int(season_id),
                    source_type="offline",
                    status="stopped",
                    started_at=moment,
                )
            )
            .inserted_primary_key[0]
        )
    ingestor = BattleIngestor(db, EventBus())
    detail = {
        "battle_id": "777",
        "attack_name": "玩家乙",
        "report": "4b1,[[200999,1,[1,2],[1,3]]]",
    }
    payload = json.dumps(detail, separators=(",", ":")).encode()
    outcome = ingestor.ingest(
        IngestMessage(
            int(season_id),
            int(capture_id),
            "server_to_client",
            "tcp.stream:4",
            moment.replace(tzinfo=UTC),
            DecodedFrame(payload, "decoded", detail),
        )
    )
    assert outcome.battle_id is not None
    with db.transaction() as session:
        sides = (
            session.execute(
                select(t.battle_side).where(t.battle_side.c.battle_id == int(outcome.battle_id))
            )
            .mappings()
            .all()
        )
        assert len(sides) == 1
        assert sides[0]["side_code"] == "attack"
        assert sides[0]["player_name"] == "玩家乙"
        assert (
            session.scalar(
                select(func.count())
                .select_from(t.battle_hero)
                .where(t.battle_hero.c.battle_side_id == sides[0]["id"])
            )
            == 0
        )


async def test_ingestion_isolation_expiry_concurrency_and_commit_notification(db: Database) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from stzb.domain.ingestion import BattleIngestor, IngestMessage
    from stzb.protocol import DecodedFrame

    moment = datetime.now(UTC)
    with db.transaction() as session:
        season = (
            session.connection()
            .execute(t.season.insert().values(display_name="合成隔离测试", seq=1, is_current=True))
            .inserted_primary_key[0]
        )
        captures = [
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=season,
                    source_type="offline",
                    status="stopped",
                    started_at=moment.replace(tzinfo=None),
                )
            )
            .inserted_primary_key[0]
            for _ in range(3)
        ]
    bus = EventBus()
    ingestor = BattleIngestor(db, bus)
    value = {
        "battle_id": "001",
        "attack_all_hero_info": "100794,36;",
        "all_skill_info": "1,200269,10,0,0,0,0;",
        "token": "must-not-be-copied-to-summary",
    }
    payload = json.dumps(value).encode()
    message = IngestMessage(
        int(season),
        int(captures[0]),
        "server_to_client",
        "synthetic",
        moment,
        DecodedFrame(payload, "decoded", value),
        raw_payload=payload,
        raw_retention_until=moment + timedelta(minutes=5),
        source_context_key="same-text-does-not-verify-identity",
    )
    async with bus.subscribe() as queue:
        first = await asyncio.to_thread(ingestor.ingest, message)
        event = await asyncio.wait_for(queue.get(), timeout=2)
        assert event.name == "battle.created"
        # 收到通知时，独立连接已经能查询到提交的行。
        with db.transaction() as session:
            assert (
                session.scalar(select(t.battle.c.id).where(t.battle.c.id == int(first.battle_id)))
                is not None
            )
    second = ingestor.ingest(replace(message, capture_session_id=int(captures[1])))
    assert first.battle_id != second.battle_id
    # 明确验证的范围可跨会话关联；仅上下文文本相同不能。
    verified = ingestor.ingest(replace(message, identity_context_verified=True))
    third = ingestor.ingest(
        replace(message, capture_session_id=int(captures[2]), identity_context_verified=True)
    )
    # 首会话重复消息保留原始来源的隔离范围。
    assert verified.duplicate_source
    assert third.battle_id != first.battle_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(ingestor.ingest, [message, message]))
    assert all(item.duplicate_source for item in outcomes)
    with db.transaction() as session:
        assert (
            session.scalar(
                select(t.source_message.c.seen_count).where(
                    t.source_message.c.id == int(first.source_message_id)
                )
            )
            == 4
        )
        summaries = session.execute(select(t.battle.c.raw_summary_json)).scalars().all()
        assert "must-not-be-copied" not in json.dumps(summaries)
        session.execute(
            t.source_message.update().values(
                raw_retention_until=(moment - timedelta(minutes=1)).replace(tzinfo=None)
            )
        )
    ingestor.purge_expired()
    with db.transaction() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(t.source_message)
                .where(t.source_message.c.raw_payload.is_not(None))
            )
            == 0
        )

    # 来源成功插入后，后续快照写入异常也必须回滚，且不发送通知。
    original = ingestor._snapshots

    def failing(*args: object) -> None:
        raise RuntimeError("synthetic transaction failure")

    ingestor._snapshots = failing
    changed = {**value, "battle_id": "002"}
    changed_payload = json.dumps(changed).encode()
    async with bus.subscribe() as queue:
        with pytest.raises(RuntimeError):
            ingestor.ingest(
                replace(
                    message,
                    frame=DecodedFrame(changed_payload, "decoded", changed),
                    raw_payload=None,
                )
            )
        await asyncio.sleep(0)
        assert queue.empty()
    ingestor._snapshots = original
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.source_message)) == 3


def _tcp_packet(
    source: str,
    target: str,
    sport: int,
    dport: int,
    sequence: int,
    ack: int,
    flags: int,
    payload: bytes = b"",
) -> bytes:
    tcp = struct.pack("!HHIIBBHHH", sport, dport, sequence, ack, 5 << 4, flags, 65535, 0, 0)
    ip = struct.pack(
        "!BBHHHBBH4s4s",
        0x45,
        0,
        40 + len(payload),
        1,
        0,
        64,
        6,
        0,
        socket.inet_aton(source),
        socket.inet_aton(target),
    )
    return b"\x01" * 6 + b"\x02" * 6 + b"\x08\x00" + ip + tcp + payload


async def test_offline_tshark_pipeline_persists_battle_statistics(
    api: AsyncClient, db: Database
) -> None:
    season = await create_season(api)
    configuration = {
        "battle_id": "003104194",
        "attack_all_hero_info": "100794,36,8448,8448,0;",
        "all_skill_info": "1,200269,10,0,0,0,0;",
    }
    detail = {"battle_id": "003104194", "report": "4b1,[[200269,61,[1,9490],[1,3066]]]"}

    def frame(value: dict) -> bytes:
        import zlib

        payload = b"H" * 13 + zlib.compress(json.dumps(value).encode())
        return len(payload).to_bytes(4, "big") + payload

    # 已有文档只提供字段片段；本 pcap 明确为合成协议候选，不证明真实游戏布局。
    config_wire, detail_wire = frame(configuration), frame(detail)
    client, server = "192.0.2.1", "192.0.2.2"
    start = 2**32 - 2
    packets = [
        _tcp_packet(client, server, 50000, 10000, 100, 0, 0x02),
        _tcp_packet(server, client, 10000, 50000, start - 1, 101, 0x12),
        _tcp_packet(client, server, 50000, 10000, 101, start, 0x10),
        _tcp_packet(server, client, 10000, 50000, start, 101, 0x18, config_wire[:2]),
        _tcp_packet(server, client, 10000, 50000, 8, 101, 0x18, config_wire[10:]),
        _tcp_packet(server, client, 10000, 50000, 0, 101, 0x18, config_wire[2:10]),
        _tcp_packet(server, client, 10000, 50000, 0, 101, 0x18, config_wire[2:10]),
        _tcp_packet(
            server,
            client,
            10000,
            50000,
            (start + len(config_wire)) % 2**32,
            101,
            0x19,
            detail_wire,
        ),
    ]
    data = struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    for index, packet in enumerate(packets):
        data += struct.pack("<IIII", 1700000000 + index, 0, len(packet), len(packet)) + packet
    settings = api.test_settings
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "synthetic-battle.pcap").write_bytes(data)
    response = await api.post(
        "/api/capture/start",
        json={
            "season_id": season,
            "source_type": "offline",
            "input_ref": "synthetic-battle.pcap",
            "raw_retention_minutes": 0,
        },
    )
    assert response.status_code == 201, response.text
    for _ in range(100):
        state = (await api.get("/api/status")).json()
        if state["capture"]["status"] in {"stopped", "error"}:
            break
        await asyncio.sleep(0.02)
    assert state["capture"]["status"] == "stopped"
    assert state["capture"]["packet_count"] == len(packets)
    assert state["capture"]["gap_count"] == 1
    assert state["parser"]["error_message_count"] == 0, state
    listing = (await api.get("/api/battles")).json()
    assert listing["total"] == 1, state
    battle = (await api.get("/api/battles/" + listing["items"][0]["id"])).json()
    assert battle["battle_key"] == "003104194"
    assert battle["configuration_status"] == "complete"
    stats = battle["sides"][0]["heroes"][0]["stats"]
    assert (stats[0]["activation_count"], stats[0]["damage_amount"], stats[0]["rescue_amount"]) == (
        61,
        9490,
        3066,
    )
    assert all(source["direction"] == "server_to_client" for source in battle["sources"])
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.source_message)) == 2
        assert (
            session.scalar(
                select(func.count())
                .select_from(t.source_message)
                .where(t.source_message.c.raw_payload.is_not(None))
            )
            == 0
        )


def test_migration_matches_metadata_and_constraints(db: Database) -> None:
    assert db.engine is not None
    with db.engine.connect() as connection:
        assert set(inspect(connection).get_table_names()) == {
            "alembic_version",
            *t.season.metadata.tables,
        }
        differences = compare_metadata(MigrationContext.configure(connection), t.season.metadata)
        assert differences == []


@pytest.mark.parametrize("detail_first", [True, False])
async def test_array_envelope_batch_ingestion_is_atomic_and_replays_all_battles(
    api: AsyncClient, db: Database, detail_first: bool
) -> None:
    from stzb.domain.ingestion import BattleIngestor, IngestMessage
    from stzb.protocol import DecodedFrame

    season = await create_season(api)
    moment = datetime.now(UTC)
    with db.transaction() as session:
        capture = (
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=int(season),
                    source_type="offline",
                    status="stopped",
                    started_at=moment.replace(tzinfo=None),
                )
            )
            .inserted_primary_key[0]
        )
    bus = EventBus()
    ingestor = BattleIngestor(db, bus)
    values = [
        {
            "battle_id": str(index),
            "attack_all_hero_info": "100794,36;",
            "all_skill_info": "1,200269,10,0,0,0,0;",
        }
        for index in range(1, 9)
    ]

    def message(body: object) -> IngestMessage:
        envelope = ["synthetic", body, None]
        payload = json.dumps(envelope).encode()
        return IngestMessage(
            int(season),
            int(capture),
            "server_to_client",
            "synthetic",
            moment,
            DecodedFrame(payload, "decoded", envelope),
        )

    batch = message(values)
    detail = message({"battle_id": "1", "report": "4b1,[[200269,61,[1,9490],[1,3066]]]"})
    if detail_first:
        ingestor.ingest(detail)
    async with bus.subscribe() as queue:
        result = await asyncio.to_thread(ingestor.ingest, batch)
        assert len(result.battle_ids) == 8
        received = [await asyncio.wait_for(queue.get(), 2) for _ in range(8)]
        assert len({event.record_id for event in received}) == 8
        with db.transaction() as session:
            assert session.scalar(select(func.count()).select_from(t.battle)) == 8
    if not detail_first:
        ingestor.ingest(detail)
    # 重放必须更新全部关联，不能只处理关联表的第一条。
    replay = ingestor.ingest(replace(batch, captured_at=moment + timedelta(seconds=1)))
    assert replay.duplicate_source
    assert replay.battle_ids == result.battle_ids
    listing = (await api.get("/api/battles")).json()
    assert listing["total"] == 8
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.source_message)) == 2
        assert session.scalar(select(func.count()).select_from(t.battle_source_message)) == 10
        rows = session.execute(select(t.battle)).mappings().all()
        assert all(
            row["last_seen_at"] == (moment + timedelta(seconds=1)).replace(tzinfo=None)
            for row in rows
        )
        first = next(row for row in rows if row["battle_key"] == "1")
        assert first["configuration_status"] == "complete"
        stat = session.execute(select(t.battle_stat)).mappings().one()
        assert (stat["activation_count"], stat["damage_amount"], stat["rescue_amount"]) == (
            61,
            9490,
            3066,
        )

    # 同帧相同战报的两项保留冲突，来源关联仍保持唯一。
    conflict = ingestor.ingest(
        message([values[0], {**values[0], "attack_all_hero_info": "100794,40;"}])
    )
    assert len(conflict.battle_ids) == 1
    assert conflict.battle_status == "conflict"

    snapshots = ingestor._snapshots
    calls = 0

    def fail_second(*args: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("synthetic second batch row failure")
        snapshots(*args)

    ingestor._snapshots = fail_second
    async with bus.subscribe() as queue:
        with pytest.raises(RuntimeError):
            ingestor.ingest(
                message(
                    [{**value, "battle_id": str(index + 20)} for index, value in enumerate(values)]
                )
            )
        await asyncio.sleep(0)
        assert queue.empty()
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.source_message)) == 3
        assert session.scalar(select(func.count()).select_from(t.battle)) == 8
    with pytest.raises(AppError), db.transaction() as session:
        session.execute(t.season.insert().values(display_name="invalid", seq=1, status="invalid"))


def test_transactions_rollback_and_enforce_foreign_and_unique_keys(db: Database) -> None:
    with pytest.raises(RuntimeError), db.transaction() as session:
        session.execute(t.season.insert().values(display_name="rolled back", seq=1))
        raise RuntimeError("synthetic rollback")
    with db.transaction() as session:
        assert session.scalar(select(func.count()).select_from(t.season)) == 0
    with pytest.raises(AppError) as failure, db.transaction() as session:
        session.execute(t.battle_side.insert().values(battle_id=999999, side_code="attack"))
    assert failure.value.status_code == 409
    moment = now()
    with db.transaction() as session:
        season_id = (
            session.connection()
            .execute(t.season.insert().values(display_name="constraints", seq=1, is_current=True))
            .inserted_primary_key[0]
        )
        capture_id = (
            session.connection()
            .execute(
                t.capture_session.insert().values(
                    season_id=season_id, source_type="offline", status="stopped", started_at=moment
                )
            )
            .inserted_primary_key[0]
        )
        values = dict(
            season_id=season_id,
            capture_session_id=capture_id,
            direction="server_to_client",
            connection_key="synthetic",
            captured_at=moment,
            payload_sha256=b"y" * 32,
            payload_length=1,
            first_seen_at=moment,
            last_seen_at=moment,
        )
        session.execute(t.source_message.insert().values(**values))
    with pytest.raises(AppError), db.transaction() as session:
        session.execute(t.source_message.insert().values(**values))


async def test_restart_resumes_closing_season_and_stops_stale_sessions(
    db: Database, mysql_url: str, tmp_path: Path
) -> None:
    with db.transaction() as session:
        identifier = (
            session.connection()
            .execute(
                t.season.insert().values(
                    display_name="restart",
                    status="closing",
                    seq=1,
                    context_json={"_cleanup": {"task_id": "restart-test"}},
                )
            )
            .inserted_primary_key[0]
        )
        session.execute(
            t.capture_session.insert().values(
                season_id=identifier, source_type="offline", status="running", started_at=now()
            )
        )
    settings = Settings(
        _env_file=None,
        database_url=mysql_url,
        data_dir=tmp_path,
        tshark_path=str(tmp_path / "missing.exe"),
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app), base_url="http://testserver") as api,
    ):
        result = await wait_cleanup(api, str(identifier))
        assert result is not None and result["status"] == "closed"
        assert (await api.get("/api/seasons/current")).json()["season"] is None
    with db.transaction() as session:
        assert (
            session.scalar(select(t.season.c.status).where(t.season.c.id == identifier)) == "closed"
        )
        assert session.scalar(select(func.count()).select_from(t.capture_session)) == 0


async def test_roster_isolation_rejects_foreign_scope(api: AsyncClient, db: Database) -> None:
    season = await create_season(api)
    with db.transaction() as session:
        event = (
            session.connection()
            .execute(
                t.siege_event.insert().values(
                    season_id=int(season),
                    identity_scope_key="scope-a",
                    event_key="test",
                    first_seen_at=now(),
                    last_seen_at=now(),
                )
            )
            .inserted_primary_key[0]
        )
        roster = (
            session.connection()
            .execute(
                t.roster_snapshot.insert().values(
                    season_id=int(season), identity_scope_key="scope-b", captured_at=now()
                )
            )
            .inserted_primary_key[0]
        )
    response = await api.get(
        f"/api/sieges/{event}/attendance", params={"roster_snapshot_id": str(roster)}
    )
    assert response.status_code == 404


async def test_real_http_sse_delivers_committed_cleanup_event(
    db: Database, mysql_url: str, tmp_path: Path
) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = dict(os.environ)
    env.update(
        STZB_DATABASE_URL=mysql_url,
        STZB_MIGRATION_DATABASE_URL="",
        STZB_PORT=str(port),
        STZB_DATA_DIR=str(tmp_path),
        STZB_TSHARK_PATH="G:/Wireshark/tshark.exe",
    )
    with tempfile.TemporaryFile() as server_log:
        process = subprocess.Popen(
            [sys.executable, "-m", "stzb"],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=server_log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        try:
            async with AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as api:
                for _ in range(100):
                    try:
                        response = await api.get("/health")
                        if response.status_code == 200:
                            break
                    except (ConnectError, ConnectTimeout):
                        pass
                    await asyncio.sleep(0.1)
                else:
                    pytest.fail("真实 HTTP 服务未启动")
                async with api.stream("GET", "/api/events") as response:
                    assert response.status_code == 200
                    assert response.headers["content-type"].startswith("text/event-stream")
                    lines = response.aiter_lines()
                    assert (await asyncio.wait_for(anext(lines), 5)).startswith(": connected")
                    season_id = await create_season(api)
                    close = await api.post(
                        f"/api/seasons/{season_id}/close", json={"confirm": True}
                    )
                    assert close.status_code == 202
                    name = ""
                    while True:
                        line = await asyncio.wait_for(anext(lines), 5)
                        if line.startswith("event:"):
                            name = line[6:].strip()
                        if line.startswith("data:"):
                            payload = json.loads(line[5:])
                            # 创建赛季会先发 season.changed，跳过直到清理事件。
                            if name == "season.cleanup":
                                break
                    assert name == "season.cleanup"
                    assert payload["season_id"] == season_id
                    assert payload["updated_at"].endswith("Z")
                    assert set(payload) == {"record_id", "season_id", "updated_at"}
                    with db.transaction() as session:
                        assert session.scalar(
                            select(t.season.c.status).where(t.season.c.id == int(season_id))
                        ) in {"closing", "closed"}
            process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGTERM)
            process.wait(timeout=15)
            server_log.seek(0)
            assert b"service_stopped" in server_log.read()
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


async def test_lineup_stats_aggregates_cross_season_and_survives_cleanup(
    api: AsyncClient, db: Database
) -> None:
    season_id = await create_season(api)
    battle_defs = [
        (700101, "700001", 1, ("玩家甲", lineup_x()), ("玩家乙", lineup_y())),
        (700102, "700002", 1, ("玩家丙", lineup_x()), ("玩家丁", lineup_y())),
        (700103, "700003", 6, ("玩家甲", lineup_variant()), ("玩家乙", lineup_y())),
        (700104, "700004", None, ("玩家戊", lineup_x()), ("玩家己", lineup_y())),
        # 与 700102 同 battle_key 的跨采集副本：事实表主键天然去重。
        (700105, "700002", 1, ("玩家甲", lineup_x()), ("玩家乙", lineup_y())),
        # result 未知的战斗：先以 unknown 入库，随后补填升级。
        (700106, "700005", None, ("玩家甲", lineup_x()), ("玩家乙", lineup_y())),
        # NPC 战报（守方无名）：整场不计。
        (700107, "700006", 1, ("玩家庚", lineup_x()), (None, lineup_y())),
        (700108, "700007", 1, ("玩家庚", lineup_x()), ("玩家辛", lineup_z())),
    ]
    for identifier, battle_key, result_raw, attack, defend in battle_defs:
        seed_lineup_battle(
            db,
            season_id,
            identifier,
            battle_key,
            result_raw,
            [("attack", attack[0], attack[1]), ("defend", defend[0], defend[1])],
        )
    for external_id, display_name in (
        ("888881", "武将甲"),
        ("888882", "武将乙"),
        ("888883", "武将丙"),
        ("999991", "武将丁"),
        ("999992", "武将戊"),
    ):
        created = await api.post(
            "/api/references",
            json={
                "reference_type": "hero",
                "external_id": external_id,
                "display_name": display_name,
                "source": "合成测试",
                "status": "active",
            },
        )
        assert created.status_code == 201, created.text
    for external_id, display_name in (("200269", "参考战法"), ("200270", "参考战法乙")):
        created = await api.post(
            "/api/references",
            json={
                "reference_type": "skill",
                "external_id": external_id,
                "display_name": display_name,
                "source": "合成测试",
                "status": "active",
            },
        )
        assert created.status_code == 201, created.text
    sync_player_teams(db, season_id, *[battle[0] for battle in battle_defs])
    second = await api.post("/api/seasons", json={"display_name": "第二赛季"})
    assert second.status_code == 201, second.text
    assert second.json()["seq"] == 2
    season_two = second.json()["id"]
    # 跨赛季同 battle_key：事实主键含 season_seq，不冲突、分别计数。
    seed_lineup_battle(
        db,
        season_two,
        700201,
        "700001",
        0,
        [("attack", "玩家甲", lineup_x()), ("defend", "玩家乙", lineup_y())],
    )
    sync_player_teams(db, season_two, 700201)

    page = (await api.get("/api/lineup-stats")).json()
    assert page["season"] is None
    assert page["total"] == 3
    assert [item["battle_stats"]["battles"] for item in page["items"]] == [7, 6, 1]
    x = page["items"][0]
    # 同 battle_key 副本按事实主键合并，玩家字段跟随最近观察：B 场的丙被 E 场的甲覆盖。
    assert x["player_count"] == 3 and x["season_count"] == 2
    assert [hero["position_no"] for hero in x["heroes"]] == [1, 2, 3]
    assert x["heroes"][0]["hero_name"] == "武将甲"
    assert x["heroes"][0]["hero_level"] is None and x["heroes"][0]["treasure_ref"] is None
    assert x["heroes"][0]["skills"] == []
    stats = x["battle_stats"]
    assert stats["wins"] == 3 and stats["losses"] == 1 and stats["draws"] == 1
    assert stats["battles"] - stats["wins"] - stats["losses"] - stats["draws"] == 2
    assert stats["win_rate"] == 0.4286 and stats["draw_rate"] == 0.1429
    assert len(x["versions"]) == 2
    v1, v2 = x["versions"]
    assert v1["battle_stats"]["battles"] == 6 and v1["battle_stats"]["wins"] == 3
    assert v1["player_count"] == 3 and v1["season_count"] == 2
    assert len(v1["heroes"][0]["skills"]) == 3
    assert all(
        skill["skill_name"] == "参考战法" for hero in v1["heroes"] for skill in hero["skills"]
    )
    assert v2["battle_stats"]["battles"] == 1 and v2["battle_stats"]["draws"] == 1
    assert v2["battle_stats"]["draw_rate"] == 1.0 and v2["player_count"] == 1
    assert v2["season_count"] == 1
    assert [skill["skill_ref"] for hero in v2["heroes"] for skill in hero["skills"]].count(
        "200270"
    ) == 1
    # 守方视角换算：阵容乙多为守方，守方胜局不被计成负局。
    y = page["items"][1]
    assert y["battle_stats"]["wins"] == 1 and y["battle_stats"]["losses"] == 2
    assert y["battle_stats"]["draws"] == 1 and y["player_count"] == 2
    z = page["items"][2]
    assert z["battle_stats"]["losses"] == 1 and z["battle_stats"]["win_rate"] == 0.0

    # 胜负补填：重复入库后 unknown 升级为已知（首个已知胜负为准，已知不覆盖）。
    with db.transaction() as session:
        session.execute(
            t.battle.update()
            .where(t.battle.c.id == 700106)
            .values(result_raw=1, result_code="attack_win")
        )
    sync_player_teams(db, season_id, 700106)
    upgraded = (await api.get("/api/lineup-stats")).json()
    x = upgraded["items"][0]
    stats = x["battle_stats"]
    assert stats["wins"] == 4 and stats["losses"] == 1 and stats["battles"] == 7
    assert stats["battles"] - stats["wins"] - stats["losses"] - stats["draws"] == 1
    assert stats["win_rate"] == 0.5714
    assert x["versions"][0]["battle_stats"]["battles"] == 6
    assert x["versions"][0]["battle_stats"]["wins"] == 4
    y = upgraded["items"][1]
    assert y["battle_stats"]["losses"] == 3

    # 跨赛季保留：清空第二赛季战报后统计不变（事实表无 season/battle 外键）。
    with db.transaction() as session:
        session.execute(delete(t.battle).where(t.battle.c.season_id == int(season_two)))
    retained = (await api.get("/api/lineup-stats")).json()
    assert [item["battle_stats"]["battles"] for item in retained["items"]] == [7, 6, 1]
    assert retained["items"][0]["season_count"] == 2
    assert retained["items"][0]["battle_stats"]["wins"] == 4

    filtered = (await api.get("/api/lineup-stats", params={"hero_name": "武将甲"})).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["signature"] == retained["items"][0]["signature"]
    by_ref = (await api.get("/api/lineup-stats", params={"hero_name": "999991"})).json()
    assert by_ref["total"] == 1 and by_ref["items"][0]["player_count"] == 2
    sparse = (await api.get("/api/lineup-stats", params={"min_battles": 7})).json()
    assert sparse["total"] == 1 and sparse["items"][0]["battle_stats"]["battles"] == 7
    paged = (await api.get("/api/lineup-stats", params={"page_size": 1, "page": 2})).json()
    assert paged["total"] == 3 and paged["items"][0]["battle_stats"]["battles"] == 6
    # 排序：胜率序与场次序一致（X 0.5714 > Y 0.1667 > Z 0）；平局率序为 Y(1/6) > X(1/7) > Z(0)。
    by_rate = (await api.get("/api/lineup-stats", params={"sort_by": "win_rate"})).json()
    assert [item["signature"] for item in by_rate["items"]] == [
        item["signature"] for item in retained["items"]
    ]
    by_draw = (await api.get("/api/lineup-stats", params={"sort_by": "draw_rate"})).json()
    assert [item["signature"] for item in by_draw["items"]] == [
        retained["items"][1]["signature"],
        retained["items"][0]["signature"],
        retained["items"][2]["signature"],
    ]


def test_initial_migration_can_downgrade_and_upgrade(
    db: Database, mysql_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # mysql_url 只能来自本文件创建的随机独立测试库。
    assert (make_url(mysql_url).database or "").startswith("stzb_test_api_")
    monkeypatch.setenv("STZB_MIGRATION_DATABASE_URL", mysql_url)
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.downgrade(config, "base")
    assert db.engine is not None
    assert inspect(db.engine).get_table_names() == ["alembic_version"]
    command.upgrade(config, "head")
    with db.engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), t.season.metadata) == []
