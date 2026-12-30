"""仅归一化开发文档已核对的战报字段，不推断未知枚举和空值。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal

PARSER_VERSION = "battle-parser-0.9"
SideCode = Literal["attack", "defend"]
_SIDES: tuple[SideCode, ...] = ("attack", "defend")
_MAX_VALUE = 2**64 - 1
_MAX_NAME = 128


@dataclass(frozen=True, slots=True)
class SideSnapshot:
    player_ref: str | None
    player_name: str | None
    alliance_ref: str | None
    alliance_name: str | None
    raw_fields: dict[str, Any]


@dataclass(frozen=True, slots=True)
class SkillSnapshot:
    slot_no: int
    skill_ref: str | None
    skill_level: int | None
    slot_status: Literal["configured", "confirmed_empty", "unknown"]
    raw_fields: dict[str, Any]


@dataclass(frozen=True, slots=True)
class HeroSnapshot:
    side_code: SideCode
    position_no: int
    original_index: int
    hero_ref: str
    hero_level: int | None
    position_status: Literal["confirmed", "unknown"]
    raw_fields: dict[str, Any]
    skills: tuple[SkillSnapshot, ...] = ()
    troop_code: str | None = None
    redness: int | None = None
    treasure_ref: str | None = None


@dataclass(frozen=True, slots=True)
class BattleStat:
    stat_key: str
    skill_ref: str
    activation_count: int | None
    damage_amount: int | None
    rescue_amount: int | None
    stat_status: Literal["verified", "partial", "unknown"]
    raw_fragment: Any
    side_code: SideCode | None = None
    position_no: int | None = None


@dataclass(frozen=True, slots=True)
class BattleParseResult:
    status: Literal["parsed", "partial", "ignored", "error"]
    message_kind: Literal["configuration", "detail", "unknown"]
    battle_key: str | None
    configuration_present: bool = False
    detail_present: bool = False
    sides: dict[SideCode, tuple[HeroSnapshot, ...]] = field(default_factory=dict)
    side_info: dict[SideCode, SideSnapshot] = field(default_factory=dict)
    stats: tuple[BattleStat, ...] = ()
    raw_fields: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    parser_version: str = PARSER_VERSION


def _external_id(value: Any, maximum: int = 64) -> str | None:
    # 不将浮点数、布尔值、数组、对象转换成貌似合法的 ID。
    if type(value) is int:
        value = str(value) if value >= 0 else None
    if not isinstance(value, str) or not value or len(value) > maximum:
        return None
    if not re.fullmatch(r"[0-9]+", value):
        return None
    return value


def _integer(value: Any, maximum: int = 65535) -> int | None:
    text = _external_id(value, maximum=20)
    if text is None:
        return None
    number = int(text)
    return number if number <= maximum else None


def _side_identity(
    message: Mapping[str, Any], side: SideCode, warnings: list[str]
) -> SideSnapshot | None:
    """提取已核对的双方身份字段；空字符串视为缺失（NPC 战报正常形态）。"""
    values: dict[str, str | None] = {}
    for key, maximum in (("name", _MAX_NAME), ("union_name", _MAX_NAME)):
        value = message.get(f"{side}_{key}")
        if value is None:
            values[key] = None
        elif not isinstance(value, str) or len(value) > maximum:
            warnings.append(f"{side}_{key}_invalid")
            values[key] = None
        else:
            values[key] = value or None
    for key in ("role_id", "unionid"):
        value = message.get(f"{side}_{key}")
        if value is None:
            values[key] = None
        elif type(value) is int and 0 <= value <= _MAX_VALUE:
            # 同盟 ID 在详情消息里是纯数字整数（如 1009）；按十进制字符串保留。
            values[key] = str(value)
        elif isinstance(value, str):
            if not value:
                # 空字符串视为缺失（NPC 战报正常形态），不告警。
                values[key] = None
            elif len(value) > 64 or not re.fullmatch(r"[0-9A-Za-z]{1,64}", value):
                warnings.append(f"{side}_{key}_invalid")
                values[key] = None
            else:
                values[key] = value
        else:
            warnings.append(f"{side}_{key}_invalid")
            values[key] = None
    if all(value is None for value in values.values()):
        return None
    return SideSnapshot(
        player_ref=values["role_id"],
        player_name=values["name"],
        alliance_ref=values["unionid"],
        alliance_name=values["union_name"],
        raw_fields={
            key: message[f"{side}_{key}"]
            for key in ("name", "union_name", "role_id", "unionid")
            if message.get(f"{side}_{key}") is not None
        },
    )


def _heroes(value: Any, side: SideCode, warnings: list[str]) -> list[HeroSnapshot]:
    if value is None:
        return []
    if not isinstance(value, str) or len(value) > 4096:
        warnings.append(f"{side}_heroes_invalid")
        return []
    if not value:
        # NPC 守军等条目整串为空属正常形态，不告警。
        return []
    groups = value.removesuffix(";").split(";")
    if len(groups) > 3:
        warnings.append(f"{side}_heroes_limit")
        return []
    result: list[HeroSnapshot] = []
    for index, group in enumerate(groups):
        fields = group.split(",")
        hero_ref = _external_id(fields[0])
        if hero_ref is None or hero_ref == "0":
            # 同盟列表等消息的未上阵槽位是全 0 组，属正常形态；非全 0 的无效组仍告警。
            if any(field != "0" for field in fields):
                warnings.append(f"{side}_hero_{index}_invalid")
            continue
        level = _integer(fields[1]) if len(fields) > 1 else None
        if level is None:
            warnings.append(f"{side}_hero_{index}_unknown_level")
        result.append(
            HeroSnapshot(side, index + 1, index, hero_ref, level, "unknown", {"values": fields})
        )
    return result


def _skills(value: Any, sides: dict[SideCode, list[HeroSnapshot]], warnings: list[str]) -> None:
    if value is None:
        return
    if not isinstance(value, str) or len(value) > 8192:
        warnings.append("skills_invalid")
        return
    if not value:
        # 与空的 *_all_hero_info 成对出现，属正常形态，不告警。
        return
    groups = value.removesuffix(";").split(";")
    if len(groups) > 6:
        warnings.append("skill_groups_limit")
        return
    seen: set[int] = set()
    for group in groups:
        fields = group.split(",")
        position = _integer(fields[0], 6)
        if position is None or position == 0 or position in seen:
            warnings.append("skill_group_invalid_or_duplicate")
            continue
        seen.add(position)
        side: SideCode = "attack" if position <= 3 else "defend"
        # 攻方组1~3 正序（组n→第n位）；守方组4~6 按全局槽位镜像（组4→第3位前锋、组6→第1位大营）。
        # 2026-11-28 以自带战法确证：魏武之世(200023)在组4归前锋曹操、火兽冲锋(200730)在组6
        # 归大营祝融夫人；黄天余音(200685)在组6归大营张宁、西乡武功(200791)在组4归前锋朱儁。
        original = (position - 1) % 3 if side == "attack" else 6 - position
        candidates = [hero for hero in sides[side] if hero.original_index == original]
        if len(candidates) != 1:
            # 未上阵槽位的战法组是全 0 占位；带真实引用的异常组仍告警。
            if any(field != "0" for field in fields[1:]):
                warnings.append("skill_group_without_hero")
            continue
        skills: list[SkillSnapshot] = []
        if len(fields) != 7:
            warnings.append("skill_group_partial")
        for slot in range(1, 4):
            pair = fields[2 * slot - 1 : 2 * slot + 1]
            ref = _external_id(pair[0]) if pair else None
            level = _integer(pair[1]) if len(pair) == 2 else None
            status: Literal["configured", "unknown"] = "configured"
            if ref is None or ref == "0" or level is None:
                status = "unknown"
                absent = (ref == "0" or pair[:1] == ["0"]) and (len(pair) < 2 or pair[1] == "0")
                # 「0,0」空战法槽是正常形态；「0」配异常等级等其他形态仍标记。
                if not absent:
                    warnings.append("skill_slot_unknown")
                if ref == "0":
                    ref, level = None, None
            skills.append(SkillSnapshot(slot, ref, level, status, {"values": pair}))
        hero = candidates[0]
        sides[side][sides[side].index(hero)] = replace(hero, skills=tuple(skills))


# 双方 *_all_hero_info 都按大营→前锋排列，defend/attack_base_heroid 即首位大营武将
# （2026-11-28 经用户在游戏内核对三例：已核对样本、御乄洛鸿、秋初丨猪猪恒）。
# 战报界面防守方卡片是镜像显示（前锋在上），本站统一按大营优先原序展示：
# 展示位置号 = 原始序号 + 1，攻守两侧规则一致。
# 只有这个已核对阵容升级 position_status=confirmed；其它阵容仍以 unknown 暂存。
_POSITION_SAMPLE: dict[SideCode, tuple[str, ...]] = {
    "attack": ("100794", "100771", "100474"),
    "defend": ("102010", "100148", "102007"),
}


def _positions(sides: dict[SideCode, list[HeroSnapshot]]) -> None:
    for side in ("attack", "defend"):
        code: SideCode = side
        verified = tuple(h.hero_ref for h in sides[code]) == _POSITION_SAMPLE[code]
        sides[code] = [
            replace(
                hero,
                position_no=hero.original_index + 1,
                position_status="confirmed" if verified else "unknown",
                raw_fields={
                    **hero.raw_fields,
                    "position_mapping_version": (
                        "observed-lineup-1" if verified else "roster-camp-first-1"
                    ),
                },
            )
            for hero in sides[code]
        ]


def _troop_codes(value: Any) -> list[str] | None:
    """hero_type 原串形如 "d,d,d,d,"（4 个 1~6 位数字 + 尾逗号），其余形状未见过不解析。"""
    if not isinstance(value, str) or len(value) > 64:
        return None
    tokens = value.split(",")
    if len(tokens) != 5 or tokens[4] != "":
        return None
    if not all(re.fullmatch(r"[0-9]{1,6}", token) for token in tokens[:4]):
        return None
    return tokens[:4]


def _attach_troop_codes(
    message: Mapping[str, Any], sides: dict[SideCode, list[HeroSnapshot]], warnings: list[str]
) -> None:
    """出战兵种编码逐槽对位（2026-11-29 抓包 32 样本、同玩家同武将零冲突核对）：
    攻方串 = [冗位0, 大营, 中军, 前锋]；守方串 = [前锋, 中军, 大营, 冗位0]（镜像，
    与守方战法组镜像一致）。形状不符保留原串备核对，不给武将挂码。"""
    for side in _SIDES:
        codes = _troop_codes(message.get(f"{side}_hero_type"))
        if codes is None:
            if message.get(f"{side}_hero_type") is not None:
                warnings.append(f"{side}_hero_type_invalid")
            continue
        sides[side] = [
            replace(
                hero,
                troop_code=codes[
                    hero.original_index + 1 if side == "attack" else 2 - hero.original_index
                ],
            )
            for hero in sides[side]
        ]


def _advance_redness(value: Any) -> list[int] | None:
    """advance 原串形如 "a,b,c,d,e,f;..."：每武将一组 6 值，首值 = 进阶次数（红度），
    共 4 组与 hero_type 同布局（冗位组恒全 0）；其余 5 值含义未核对不解释。"""
    if not isinstance(value, str) or len(value) > 256:
        return None
    groups = value.removesuffix(";").split(";")
    if len(groups) != 4:
        return None
    result: list[int] = []
    for group in groups:
        fields = group.split(",")
        redness = _integer(fields[0]) if fields and fields[0] else None
        if redness is None or redness > 5:
            return None
        result.append(redness)
    return result


def _attach_redness(
    message: Mapping[str, Any], sides: dict[SideCode, list[HeroSnapshot]], warnings: list[str]
) -> None:
    """进阶次数逐槽对位（2026-11-29 抓包 139 侧样本、192 个玩家武将组合零冲突核对，
    已知样本张春华 5 红吻合）：组串与 *_hero_type 同布局（攻方 [冗位, 大营, 中军, 前锋]、
    守方镜像），每组首值 = 红度。形状不符不挂值并告警。"""
    for side in _SIDES:
        redness = _advance_redness(message.get(f"{side}_advance"))
        if redness is None:
            if message.get(f"{side}_advance") is not None:
                warnings.append(f"{side}_advance_invalid")
            continue
        sides[side] = [
            replace(
                hero,
                redness=redness[
                    hero.original_index + 1 if side == "attack" else 2 - hero.original_index
                ],
            )
            for hero in sides[side]
        ]


def _gear_groups(value: Any) -> list[list[str]] | None:
    """gear_info 原串形如 "a,b,c;a,b,c;a,b,c;a,b,c;"（4 组×3 值，尾分号），其余形状未见过不解析。"""
    if not isinstance(value, str) or len(value) > 256:
        return None
    groups = value.removesuffix(";").split(";")
    if len(groups) != 4:
        return None
    result: list[list[str]] = []
    for group in groups:
        fields = group.split(",")
        if len(fields) != 3 or not all(re.fullmatch(r"[0-9]{1,6}", field) for field in fields):
            return None
        result.append(fields)
    return result


def _attach_gear_info(
    message: Mapping[str, Any], sides: dict[SideCode, list[HeroSnapshot]], warnings: list[str]
) -> None:
    """出战宝物逐槽对位（2026-12-30 抓包 8 条消息核对：同一玩家同武将跨消息零冲突，
    NPC 侧恒全 0）：组串与 *_hero_type 同布局（攻方 [冗位, 大营, 中军, 前锋]、守方镜像）。
    每组 3 值中首值 = 宝物 ID；后两值含义未核对不解释，原样留存备核对。
    形状不符保留原串备核对，不给武将挂 ID。
    注意该字段前缀是 attacker_/defender_（与 *_force 同族），不是 attack_/defend_。"""
    for side in _SIDES:
        prefix = "attacker" if side == "attack" else "defender"
        groups = _gear_groups(message.get(f"{prefix}_gear_info"))
        if groups is None:
            if message.get(f"{prefix}_gear_info") is not None:
                warnings.append(f"{prefix}_gear_info_invalid")
            continue
        updated: list[HeroSnapshot] = []
        for hero in sides[side]:
            group = groups[hero.original_index + 1 if side == "attack" else 2 - hero.original_index]
            updated.append(
                replace(
                    hero,
                    treasure_ref=group[0] if group[0] != "0" else None,
                    raw_fields={**hero.raw_fields, "gear_values": group},
                )
            )
        sides[side] = updated


def _metric(value: Any, warnings: list[str], round_no: int) -> int | None:
    # 杀伤/救援二元组首项是回合标记，与所在 4bN 段编号一致（多回合回放样本核对）。
    if value == []:
        return None
    if (
        not isinstance(value, list)
        or len(value) != 2
        or type(value[0]) is not int
        or value[0] != round_no
    ):
        warnings.append("4b_metric_unknown")
        return None
    result = _integer(value[1], _MAX_VALUE)
    if result is None:
        warnings.append("4b_metric_invalid")
    return result


def _stats(report: Any, warnings: list[str]) -> list[BattleStat]:
    if report is None:
        return []
    if not isinstance(report, str) or len(report) > 512 * 1024:
        warnings.append("report_invalid")
        return []
    # 已核对两种布局：独立统计消息只有一个 4b1 段；详情回放文本以 # 分节，
    # 内嵌逐回合的 4bN 段（N=回合号，形状与 4b1 相同）。其余分节不作解释。
    matches = list(re.finditer(r"(?:^|[;|#])4b([0-9]{1,2}),", report))
    if not matches:
        warnings.append("report_layout_unverified")
        return []
    if len(matches) > 16:
        warnings.append("report_4b_sections_limit")
        matches = matches[:16]
    # 多段（回放）时 stat_key 带回合后缀，同一战法在不同回合各自成行。
    replay = len(matches) > 1
    result: list[BattleStat] = []
    for match in matches:
        round_no = match.group(1)
        round = int(round_no)
        try:
            value, _ = json.JSONDecoder().raw_decode(report[match.end() :])
        except (ValueError, RecursionError):
            warnings.append("4b_report_invalid_json")
            continue
        if not isinstance(value, list) or len(value) > 64:
            warnings.append("4b_report_invalid_shape")
            continue
        seen: set[str] = set()
        for item in value:
            if item == [0, 0]:
                continue
            if isinstance(item, list) and len(item) == 2:
                # 回放每回合的首项形如 [1,587]，含义未核对，跳过并标记。
                warnings.append("4b_summary_item_unverified")
                continue
            if not isinstance(item, list) or len(item) != 4:
                warnings.append("4b_stat_invalid")
                continue
            ref, count = _external_id(item[0]), _integer(item[1], _MAX_VALUE)
            if ref is None or ref == "0" or count is None or ref in seen:
                warnings.append("4b_stat_identity_invalid_or_duplicate")
                continue
            seen.add(ref)
            damage, rescue = _metric(item[2], warnings, round), _metric(item[3], warnings, round)
            status: Literal["verified", "partial"] = (
                "verified" if damage is not None and rescue is not None else "partial"
            )
            stat_key = f"{ref}#{round_no}" if replay else ref
            result.append(BattleStat(stat_key, ref, count, damage, rescue, status, item))
    return result


def _envelope_entries(message: Any) -> list[Mapping[str, Any]]:
    """已观察的两种封装：[int|str, [条目...], int] 批量；[[条目, ...], ...] 增量列表。

    增量列表每项是 [战报配置, int, int, int, int]，只取首元素，不猜测其余字段。
    """
    if isinstance(message, Mapping):
        return [message]
    if not isinstance(message, list):
        return ()
    body = (
        message[1]
        if len(message) == 3 and not (message and isinstance(message[0], list))
        else message
    )
    if isinstance(body, Mapping):
        return [body]
    if not isinstance(body, list):
        return ()
    entries: list[Mapping[str, Any]] = []
    for item in body:
        if isinstance(item, Mapping):
            entries.append(item)
        elif isinstance(item, list) and item and isinstance(item[0], Mapping):
            entries.append(item[0])
    return entries


def parse_battle_messages(message: Any) -> tuple[BattleParseResult, ...]:
    """接收对象或已观察的数组封装；只读取已核对位置，不递归猜测业务位置。"""
    entries = _envelope_entries(message)
    if not entries:
        return ()
    if len(entries) > 1000:
        return (BattleParseResult("error", "unknown", None, warnings=("battle_batch_limit",)),)
    return tuple(parse_battle_message(item) for item in entries)


def parse_battle_message(message: Mapping[str, Any]) -> BattleParseResult:
    """返回可验证事实；原始全文仅由来源载荷保留策略管理。"""

    if not isinstance(message, Mapping):
        return BattleParseResult("ignored", "unknown", None, warnings=("message_not_object",))
    battle_key = _external_id(message.get("battle_id"), 128)
    if battle_key is None:
        return BattleParseResult("ignored", "unknown", None, warnings=("battle_id_invalid",))
    warnings: list[str] = []
    sides: dict[SideCode, list[HeroSnapshot]] = {
        "attack": _heroes(message.get("attack_all_hero_info"), "attack", warnings),
        "defend": _heroes(message.get("defend_all_hero_info"), "defend", warnings),
    }
    _skills(message.get("all_skill_info"), sides, warnings)
    _positions(sides)
    _attach_troop_codes(message, sides, warnings)
    _attach_redness(message, sides, warnings)
    _attach_gear_info(message, sides, warnings)
    side_info = {
        side: identity
        for side in _SIDES
        if (identity := _side_identity(message, side, warnings)) is not None
    }
    stats = _stats(message.get("report"), warnings)
    configuration = any(sides.values())
    detail = bool(stats)
    if not configuration and not stats:
        return BattleParseResult(
            "ignored", "unknown", battle_key, warnings=tuple(warnings) or ("no_supported_fields",)
        )
    # 原始枚举只保留经过限长的标量；不把未知身份/令牌/整个 report 永久复制到业务表。
    raw_fields = {
        key: message[key]
        for key in (
            "attack_base_heroid",
            "defend_base_heroid",
            "attack_base_level",
            "defend_base_level",
            "attacker_force",
            "defender_force",
            "city_type",
            "fight_type",
            "npc",
            "is_ai",
            # 单场对位战斗的进攻方视角胜负枚举（2026-12-30 实战核对：1=攻胜 0=攻败 6=平局）。
            "result",
        )
        if type(message.get(key)) is int and abs(message[key]) <= _MAX_VALUE
    }
    # *_hero_type / *_advance / *_gear_info 已按已核对布局解码；原串仍留存备核对与迁移回填。
    for key in (
        "attack_hero_type",
        "defend_hero_type",
        "attack_advance",
        "defend_advance",
        "attacker_gear_info",
        "defender_gear_info",
    ):
        value = message.get(key)
        if isinstance(value, str) and len(value) <= (
            256 if key.endswith(("advance", "gear_info")) else 128
        ):
            raw_fields[key] = value
    return BattleParseResult(
        status="partial"
        if warnings or any(stat.stat_status == "partial" for stat in stats)
        else "parsed",
        message_kind="configuration" if configuration else "detail",
        battle_key=battle_key,
        configuration_present=configuration,
        detail_present=detail,
        sides={side: tuple(heroes) for side, heroes in sides.items()},
        side_info=side_info,
        stats=tuple(stats),
        raw_fields=raw_fields,
        warnings=tuple(dict.fromkeys(warnings)),
    )


__all__ = [
    "BattleParseResult",
    "BattleStat",
    "HeroSnapshot",
    "PARSER_VERSION",
    "SideSnapshot",
    "SkillSnapshot",
    "parse_battle_message",
    "parse_battle_messages",
]
