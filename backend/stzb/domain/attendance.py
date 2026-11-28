"""出勤与排行的派生查询；协议未验证时不能输出肯定的缺勤结论。"""

from sqlalchemy import select

from stzb.api.inputs import AttendanceQuery, RankingQuery
from stzb.core.errors import AppError
from stzb.domain.catalog import Catalog, Data, page_result, public, require, season_context
from stzb.storage import tables as t


class Attendance:
    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog

    def get(self, identifier: str, query: AttendanceQuery) -> Data:
        with self.catalog.db.transaction() as session:
            event = require(session, t.siege_event, identifier)
            candidates = select(t.roster_snapshot).where(
                t.roster_snapshot.c.season_id == event["season_id"],
                t.roster_snapshot.c.identity_scope_key == event["identity_scope_key"],
            )
            if query.alliance_ref is not None:
                candidates = candidates.where(
                    t.roster_snapshot.c.alliance_ref == query.alliance_ref
                )
            if query.roster_snapshot_id is not None:
                candidates = candidates.where(
                    t.roster_snapshot.c.id == int(query.roster_snapshot_id)
                )
            snapshots = list(session.execute(candidates).mappings())
            if query.roster_snapshot_id is not None and not snapshots:
                raise AppError(
                    "not_found", "名单不存在或不属于同一赛季、来源及同盟", status_code=404
                )
            anchor = event["event_time_utc"] or event["first_seen_at"]
            roster = (
                min(snapshots, key=lambda row: abs((row["captured_at"] - anchor).total_seconds()))
                if snapshots
                else None
            )
            observations, _, _ = self.catalog.observations(session, event["id"])
            if query.alliance_ref is not None:
                observations = [
                    row for row in observations if row["alliance_ref"] == query.alliance_ref
                ]
            observed = [
                row
                for row in observations
                if row["participation_status"] == "observed" and row["participant_ref"] is not None
            ]
            members: list[Data] = []
            if roster is not None:
                for member in session.execute(
                    select(t.roster_member).where(
                        t.roster_member.c.roster_snapshot_id == roster["id"]
                    )
                ).mappings():
                    matches = [
                        str(row["id"])
                        for row in observed
                        if row["participant_ref"] == member["member_ref"]
                        and member["member_status"] == "observed"
                    ]
                    members.append(
                        {
                            "member_ref": member["member_ref"],
                            "member_name": member["member_name"],
                            "attendance_status": "present" if matches else "unknown",
                            "matched_participation_ids": matches,
                        }
                    )
            return {
                "siege_event_id": str(event["id"]),
                "roster_snapshot_id": str(roster["id"]) if roster else None,
                "roster_captured_at": public(roster)["captured_at"] if roster else None,
                "roster_completeness": roster["completeness_status"] if roster else "unknown",
                "event_coverage": event["coverage_status"],
                "validation_status": "awaiting_real_samples",
                "attendance_rate": None,
                "attendance_rate_status": "unavailable",
                "members": members,
                "observed_participations": [public(row, omit={"raw_fields"}) for row in observed],
                "explanation": "攻城及名单真实协议尚未核对，不将未匹配成员判为未出勤，不计算出勤率",
            }

    def rankings(self, query: RankingQuery) -> Data:
        with self.catalog.db.transaction() as session:
            season = season_context(session, query.season_id)
            result = page_result([], 0, query.page, query.page_size, season)
            result.update(
                status="unavailable",
                dimension=query.dimension,
                metric=query.metric,
                reason="攻城事件及身份字段尚待真实样本核对，暂不开放排行",
                scope={
                    "season_id": str(season["id"]) if season else None,
                    "coverage_status": "unknown",
                    "deduplication": "尚未验证",
                    "updated_at": result["updated_at"],
                },
            )
            return result
