"""Operations agent models (06 5.7)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FigureSource(_M):
    kind: Literal["service_api", "monitor_query"]
    ref: str


class Figure(_M):
    key: Literal["occupancy", "waiting_times", "no_show_risk", "stock_alerts", "platform_health"]
    label: str
    value: dict | float | int | str | list
    unit: str | None = None
    source: FigureSource | None = None   # compose_brief drops a figure without source (ungrounded)


class FigureInput(_M):
    window_hours: int = Field(24, ge=1, le=72)


class ComposeInput(_M):
    figures: list[Figure]
    missing: list[str] = Field(default_factory=list)
    window_from: datetime
    window_to: datetime
    trigger: Literal["scheduled", "on_demand", "surge_check"] = "on_demand"


class FigureOutput(_M):
    figures: list[Figure]
    missing: list[str]


class Surge(_M):
    active: bool
    reasons: list[Literal["occupancy", "wait"]]
    occupancy_ratio: float
    p90_wait_ms: float


class BriefText(BaseModel):
    narrative: str = Field("", max_length=1200)
    recommendations: list[str] = Field(default_factory=list, max_length=5)


class ComposeOutput(_M):
    narrative: str
    recommendations: list[str]
    surge: Surge
    figures: list[Figure]
    narrative_source: Literal["model", "template"]
    reply: str


class SurgeOutput(_M):
    surge: Surge
    figures: list[Figure]
    recommendations: list[str]
    reply: str
