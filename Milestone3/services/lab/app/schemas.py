from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _B(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SampleIn(_B):
    sample_type: Literal["blood", "urine", "swab", "other"]
    collected_at: datetime | None = None


class ResultIn(_B):
    test_code: str = Field(min_length=1, max_length=12)
    value: float = Field(ge=0, allow_inf_nan=False)


class ResultsIn(_B):
    results: list[ResultIn] = Field(min_length=1, max_length=50)


class Source(_B):
    title: str = Field(max_length=200)
    url: str = Field(max_length=500)


class DraftIn(_B):
    text: str = Field(min_length=1, max_length=4000)
    sources: list[Source] = Field(default_factory=list)


class ReleaseIn(_B):
    explanation_text: str | None = Field(None, min_length=1, max_length=4000)


class RangeIn(_B):
    ref_low: float | None = None
    ref_high: float | None = None
    critical_low: float | None = None
    critical_high: float | None = None
