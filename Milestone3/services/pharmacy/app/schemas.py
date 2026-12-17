from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class VerifyIn(Strict):
    decision: str = Field(pattern="^(approve|override|reject)$")
    reason: str | None = Field(default=None, max_length=500)
    warning_refs: list[str] = Field(default_factory=list, max_length=50)


class DispenseIn(Strict):
    prescription_id: str = Field(min_length=1, max_length=24)


class ReceiveIn(Strict):
    quantity: int = Field(gt=0)
    batch_ref: str | None = Field(default=None, max_length=64)


class ReorderIn(Strict):
    reorder_level: int = Field(ge=0)
