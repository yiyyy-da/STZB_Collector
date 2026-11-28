"""应用级服务容器，向路由提供有类型的依赖。"""

from dataclasses import dataclass

from fastapi import Request

from stzb.capture.service import Capture
from stzb.core.events import EventBus
from stzb.domain.attendance import Attendance
from stzb.domain.catalog import Catalog
from stzb.domain.exports import Exports
from stzb.domain.ingestion import BattleIngestor
from stzb.domain.lifecycle import Seasons
from stzb.domain.observations import Observations


@dataclass
class Services:
    catalog: Catalog
    seasons: Seasons
    capture: Capture
    attendance: Attendance
    exports: Exports
    ingestion: BattleIngestor
    observations: Observations
    events: EventBus


def services(request: Request) -> Services:
    result: Services = request.app.state.services
    return result
