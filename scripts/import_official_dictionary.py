"""从官网武将库/战法库底层 JSON 全量导入资料映射；与 /api/references/import 共用事务逻辑。

来源记录为官方 JSON 地址，版本为响应内容的 sha256；与现有条目同名按重复跳过，
异名按冲突跳过并输出清单，不覆盖已确认名称。官方库中没有的系统 NPC 编号不处理，
按项目约束继续显示原始 ID。
"""

from __future__ import annotations

import argparse
import json
import sys
from hashlib import sha256
from typing import Any
from urllib.request import Request, urlopen

from stzb.api.inputs import ReferenceImport, ReferenceImportItem
from stzb.core.config import Settings
from stzb.domain.catalog import Catalog
from stzb.storage.database import Database

HERO_URL = "https://stzb.res.netease.com/pc/gw/20230821163204/json/hero_extra.json"
SKILL_URL = "https://stzb.res.netease.com/pc/gw/20230821163204/json/skill_extra.json"
# 宝物字典走移动版宝物库页面的底层 JSON（gph 配置 CDN）。
GEAR_URL = "https://g0.gph.netease.com/ngsocial/community/stzb/cfg/gear_id.json?gameid=g10"
# 官网 hero_extra.json 的 type 字段：武将基础兵种，仅接受已核对的取值。
BASE_TROOP_TYPES = {"骑", "步", "弓"}


def fetch(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}: {url}")
        return response.read()


def decode(payload: bytes) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload.decode("gbk")


def hero_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    """兵种来自官网字典的 type（骑/步/弓）；type_availible 是可进阶兵种候选，供后续核对。"""
    troop_type = str(entry.get("type") or "").strip()
    metadata: dict[str, Any] = {}
    if troop_type in BASE_TROOP_TYPES:
        metadata["troop_type"] = troop_type
    advanced = [
        part.strip()
        for part in str(entry.get("type_availible") or "").replace("；", "、").split("、")
        if part.strip()
    ]
    if advanced:
        metadata["troop_types_advanced"] = advanced
    return metadata


def gear_metadata(entry: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for key in ("type", "quality", "skillName", "condition"):
        value = str(entry.get(key) or "").strip()
        if value:
            metadata[key] = value
    return metadata


def build_import(
    kind: str, source: str, source_version: str, payload: Any
) -> tuple[ReferenceImport, int]:
    if not isinstance(payload, list):
        raise RuntimeError(f"{kind} 数据不是数组，官网结构可能已变化")
    items: list[ReferenceImportItem] = []
    skipped = 0
    for entry in payload:
        external_id = str(entry.get("id", ""))
        name = str(entry.get("name", "")).strip()
        if not external_id.isdigit() or not name or len(name) > 128:
            skipped += 1
            continue
        if kind == "hero":
            metadata = hero_metadata(entry)
        elif kind == "gear":
            metadata = gear_metadata(entry)
        else:
            metadata = {}
        # 宝物存为 other 类型：战报宝物名解析走 reference_data(other)。
        reference_type = "other" if kind == "gear" else kind
        items.append(
            ReferenceImportItem(
                reference_type=reference_type,
                external_id=external_id,
                display_name=name,
                metadata=metadata,
            )
        )
    items.sort(key=lambda item: item.external_id)
    if not items:
        raise RuntimeError(f"{kind} 数据为空，拒绝导入")
    return (
        ReferenceImport(items=items, source=source, source_version=source_version, status="active"),
        skipped,
    )


def run(kind: str, url: str, catalog: Catalog) -> int:
    raw = fetch(url)
    version = sha256(raw).hexdigest()
    payload = json.loads(decode(raw))
    request, skipped = build_import(kind, url, version, payload)
    result = catalog.import_references(request)
    print(
        f"[{kind}] 官方条目 {len(request.items)}，缺失名称跳过 {skipped}；"
        f"新增 {result['inserted']}，重新启用 {result['reactivated']}，"
        f"重复 {result['skipped_duplicate']}，冲突 {result['skipped_conflict']}"
    )
    for conflict in result["conflicts"]:
        existing = conflict["existing_name"]
        imported = conflict["imported_name"]
        print(
            f"  冲突 {conflict['reference_type']} {conflict['external_id']}: "
            f"现有《{existing}》 vs 导入《{imported}》，已保留现有名称"
        )
    return 0


def main() -> int:
    sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hero-url", default=HERO_URL, help="武将 JSON 地址（官网改版后可覆盖）")
    parser.add_argument("--skill-url", default=SKILL_URL, help="战法 JSON 地址（官网改版后可覆盖）")
    parser.add_argument("--gear-url", default=GEAR_URL, help="宝物 JSON 地址（官网改版后可覆盖）")
    parser.add_argument(
        "--only", choices=("hero", "skill", "gear"), help="只导入指定类型（默认全部）"
    )
    args = parser.parse_args()

    settings = Settings()
    if settings.database_url is None:
        print("尚未配置数据库连接（.env 的 STZB_DATABASE_URL），无法导入", file=sys.stderr)
        return 2
    database = Database(settings.database_url)
    try:
        catalog = Catalog(database)
        if args.only in (None, "hero"):
            run("hero", args.hero_url, catalog)
        if args.only in (None, "skill"):
            run("skill", args.skill_url, catalog)
        if args.only in (None, "gear"):
            run("gear", args.gear_url, catalog)
    except RuntimeError as error:
        print(f"导入失败：{error}", file=sys.stderr)
        return 1
    finally:
        database.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
