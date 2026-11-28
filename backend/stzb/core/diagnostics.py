"""依赖诊断公共结构，不包含凭据及完整本机路径。"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field


class DependencyStatus(BaseModel):
    status: Literal["ready", "not_configured", "unavailable", "incompatible"]
    checked_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    version: str | None = None
    reason: str | None = None
