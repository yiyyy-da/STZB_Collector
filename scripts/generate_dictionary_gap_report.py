"""生成 docs/字典缺失待补录清单.md：战报中出现但字典缺失的武将/战法编号与未知兵种码。

每个缺失项附带最近战报队伍（玩家、阵容、队友），便于在游戏内按玩家检索核对后补录。
重跑即可随库刷新快照。

用法：uv run python scripts/generate_dictionary_gap_report.py
"""

import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from sqlalchemy import text  # noqa: E402

from stzb.core.config import Settings  # noqa: E402
from stzb.domain.catalog import TROOP_CODE_NAMES  # noqa: E402
from stzb.storage.database import Database  # noqa: E402

DOCS_PATH = PROJECT_ROOT / "docs" / "字典缺失待补录清单.md"
RECENT_LIMIT = 8
POSITIONS = {1: "大营", 2: "中军", 3: "前锋"}


def bj_time(value) -> str:
    if value is None:
        return "-"
    return (value + timedelta(hours=8)).strftime("%m-%d %H:%M")


def side_label(code: str) -> str:
    return "攻" if code == "attack" else "守"


def hero_label(ref, names: dict[str, str]) -> str:
    ref = str(ref) if ref is not None else "?"
    return names.get(ref, f"ID{ref}")


def lineup_text(side_id: int, highlight_ref: str, names: dict[str, str], conn) -> str:
    rows = conn.execute(
        text(
            "select hero_ref, position_no, redness from battle_hero "
            "where battle_side_id = :sid order by position_no"
        ),
        {"sid": side_id},
    ).mappings().all()
    parts = []
    for row in rows:
        ref = str(row["hero_ref"]) if row["hero_ref"] is not None else "?"
        label = hero_label(ref, names)
        if ref == highlight_ref:
            label = f"【{label}】"
        if row["redness"] is not None:
            label += f"·{row['redness']}红"
        parts.append(f"{POSITIONS.get(row['position_no'], row['position_no'])}·{label}")
    return " / ".join(parts)


def main() -> None:
    db = Database(Settings().database_url)
    with db.transaction() as conn:
        hero_names: dict[str, str] = {}
        hero_statuses: dict[str, set[str]] = {}
        skill_names: dict[str, str] = {}
        skill_statuses: dict[str, set[str]] = {}
        for rtype, ext_id, name, status in conn.execute(
            text("select reference_type, external_id, display_name, status from reference_data")
        ).all():
            target_names, target_status = (
                (hero_names, hero_statuses) if rtype == "hero" else (skill_names, skill_statuses)
            )
            ext_id = str(ext_id)
            target_status.setdefault(ext_id, set()).add(status)
            if status == "active":
                target_names[ext_id] = name

        missing_heroes = sorted(
            (
                {"ref": str(r[0]), "n": r[1], "players": r[2], "last": r[3]}
                for r in conn.execute(
                    text(
                        "select bh.hero_ref, "
                        "count(distinct concat_ws('/', b.battle_key, bs.side_code, bh.position_no)) n, "
                        "count(distinct bs.player_name) players, max(b.last_seen_at) last "
                        "from battle_hero bh "
                        "join battle_side bs on bs.id = bh.battle_side_id "
                        "join battle b on b.id = bs.battle_id "
                        "where bh.hero_ref is not null "
                        "group by bh.hero_ref"
                    )
                ).all()
                if str(r[0]) not in hero_names
            ),
            key=lambda item: -item["n"],
        )
        missing_skills = sorted(
            (
                {"ref": str(r[0]), "n": r[1], "players": r[2], "last": r[3]}
                for r in conn.execute(
                    text(
                        "select sk.skill_ref, "
                        "count(distinct concat_ws('/', b.battle_key, bs.side_code, bh.position_no, sk.slot_no)) n, "
                        "count(distinct bs.player_name) players, max(b.last_seen_at) last "
                        "from battle_skill sk "
                        "join battle_hero bh on bh.id = sk.battle_hero_id "
                        "join battle_side bs on bs.id = bh.battle_side_id "
                        "join battle b on b.id = bs.battle_id "
                        "where sk.skill_ref is not null and sk.slot_status <> 'confirmed_empty' "
                        "group by sk.skill_ref"
                    )
                ).all()
                if str(r[0]) not in skill_names
            ),
            key=lambda item: -item["n"],
        )
        unknown_codes = sorted(
            (
                {"code": str(r[0]), "n": r[1]}
                for r in conn.execute(
                    text(
                        "select troop_code, count(*) n from battle_hero "
                        "where troop_code is not null group by troop_code"
                    )
                ).all()
                if str(r[0]) not in TROOP_CODE_NAMES
            ),
            key=lambda item: -item["n"],
        )

    lines: list[str] = []
    add = lines.append
    add("# 字典缺失待补录清单")
    add("")
    add(f"> 生成时间：{date.today().isoformat()}；来源：本机业务库快照（battle_hero / battle_skill 出现记录）。")
    add(">")
    add("> 补录入口：网页「资料映射」页面手工录入（武将=1 开头、战法=2/3 开头）。")
    add("> 每个缺失项附最近战报的完整队伍（【】标出缺失项所在武将），可在游戏内按玩家检索其阵容核对名称。")
    add("> 时间为采集时间（北京时间）；战报为网站战报 ID。")
    add(">")
    add(f"> 武将字典缺失：{len(missing_heroes)} 个编号；"
        f"战法字典缺失：{len(missing_skills)} 个编号；"
        f"兵种码表未收录：{len(unknown_codes)} 个码"
        + (f"（{', '.join(i['code'] for i in unknown_codes)}）" if unknown_codes else ""))
    add("")

    if missing_heroes:
        add("## 一、武将字典缺失")
        add("")
        hero_sql = text(
            "select b.battle_key, max(b.last_seen_at) last_seen_at, bs.side_code, "
            "max(bs.player_name) player_name, max(bs.alliance_name) alliance_name, "
            "max(bs.id) battle_side_id, bh.position_no, "
            "max(bh.hero_level) hero_level, max(bh.redness) redness, max(bh.troop_code) troop_code "
            "from battle_hero bh join battle_side bs on bs.id = bh.battle_side_id "
            "join battle b on b.id = bs.battle_id "
            "where bh.hero_ref = :ref "
            "group by b.battle_key, bs.side_code, bh.position_no "
            "order by last_seen_at desc limit :lim"
        )
        for item in missing_heroes:
            ref = item["ref"]
            extra = "；库内有非 active 旧条目" if ref in hero_statuses else ""
            players = f"{item['players']} 名玩家" if item["players"] else "无玩家记录（疑似 NPC/驻守）"
            add(f"### {ref}（出现 {item['n']} 次，{players}，最近 {bj_time(item['last'])}{extra}）")
            add("")
            add("| 采集时间 | 战报 | 攻/守 | 玩家（同盟） | 位置 | 等级 | 红度 | 兵种码 | 同队阵容（大营→前锋） |")
            add("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
            with db.transaction() as conn:
                for row in conn.execute(hero_sql, {"ref": ref, "lim": RECENT_LIMIT}).mappings():
                    cells = [
                        bj_time(row["last_seen_at"]),
                        f"{row['battle_key']}",
                        side_label(row["side_code"]),
                        f"{row['player_name'] or '?'}（{row['alliance_name'] or '?'}）",
                        POSITIONS.get(row["position_no"], row["position_no"]),
                        str(row["hero_level"] if row["hero_level"] is not None else "-"),
                        f"{row['redness']}红" if row["redness"] is not None else "-",
                        row["troop_code"] or "-",
                        lineup_text(row["battle_side_id"], ref, hero_names, conn),
                    ]
                    add("| " + " | ".join(cells) + " |")
            if item["n"] > RECENT_LIMIT:
                add(f"| … 其余 {item['n'] - RECENT_LIMIT} 条略 |  |  |  |  |  |  |  |  |")
            add("")

    if missing_skills:
        add("## 二、战法字典缺失")
        add("")
        skill_sql = text(
            "select b.battle_key, max(b.last_seen_at) last_seen_at, bs.side_code, "
            "max(bs.player_name) player_name, max(bs.alliance_name) alliance_name, "
            "max(bs.id) battle_side_id, max(bh.hero_ref) hero_ref, sk.slot_no, "
            "max(sk.skill_level) skill_level "
            "from battle_skill sk join battle_hero bh on bh.id = sk.battle_hero_id "
            "join battle_side bs on bs.id = bh.battle_side_id "
            "join battle b on b.id = bs.battle_id "
            "where sk.skill_ref = :ref and sk.slot_status <> 'confirmed_empty' "
            "group by b.battle_key, bs.side_code, bh.position_no, sk.slot_no "
            "order by last_seen_at desc limit :lim"
        )
        for item in missing_skills:
            ref = item["ref"]
            extra = "；库内有非 active 旧条目" if ref in skill_statuses else ""
            players = f"{item['players']} 名玩家" if item["players"] else "无玩家记录"
            add(f"### {ref}（出现 {item['n']} 次，{players}，最近 {bj_time(item['last'])}{extra}）")
            add("")
            add("| 采集时间 | 战报 | 攻/守 | 玩家（同盟） | 携带武将（【】为携带者） | 槽位 | 战法等级 |")
            add("| --- | --- | --- | --- | --- | --- | --- |")
            with db.transaction() as conn:
                for row in conn.execute(skill_sql, {"ref": ref, "lim": RECENT_LIMIT}).mappings():
                    cells = [
                        bj_time(row["last_seen_at"]),
                        f"{row['battle_key']}",
                        side_label(row["side_code"]),
                        f"{row['player_name'] or '?'}（{row['alliance_name'] or '?'}）",
                        lineup_text(row["battle_side_id"], str(row["hero_ref"]), hero_names, conn),
                        f"槽{row['slot_no']}",
                        str(row["skill_level"] if row["skill_level"] is not None else "-"),
                    ]
                    add("| " + " | ".join(cells) + " |")
            if item["n"] > RECENT_LIMIT:
                add(f"| … 其余 {item['n'] - RECENT_LIMIT} 条略 |  |  |  |  |  |  |")
            add("")

    add("## 三、兵种码表未收录")
    add("")
    add("战报出战兵种码不在 `backend/stzb/domain/catalog.py` 的 `TROOP_CODE_NAMES`，"
        "当前按字典兜底显示基础兵种（骑/步/弓）。")
    add("请在游戏内核对下列武将的实际兵种名称后补进码表（未定名不猜测）。")
    add("")
    if unknown_codes:
        add("| 码 | 出现次数 | 出现的武将（次数） |")
        add("| --- | --- | --- |")
        with db.transaction() as conn:
            for item in unknown_codes:
                heroes = conn.execute(
                    text(
                        "select bh.hero_ref, count(*) n from battle_hero bh "
                        "where bh.troop_code = :code group by bh.hero_ref order by n desc"
                    ),
                    {"code": item["code"]},
                ).all()
                hero_text = "、".join(
                    f"{hero_label(h[0], hero_names)}×{h[1]}" for h in heroes
                )
                add(f"| {item['code']} | {item['n']} | {hero_text} |")
        add("")
    else:
        add("无。")
        add("")

    DOCS_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已生成 {DOCS_PATH}")
    print(f"武将缺失 {len(missing_heroes)} / 战法缺失 {len(missing_skills)} / 兵种码未收录 {len(unknown_codes)}")


if __name__ == "__main__":
    main()
