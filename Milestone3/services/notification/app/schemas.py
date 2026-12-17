from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Recipient(_In):
    type: Literal["patient", "doctor", "role"]
    ref: str = Field(min_length=1, max_length=64)


class Related(_In):
    type: str = Field(min_length=1, max_length=32)
    id: str = Field(min_length=1, max_length=64)


class NotificationIn(_In):
    recipient: Recipient
    template_code: str = Field(min_length=1, max_length=48)
    params: dict[str, str] = Field(default_factory=dict)
    channel: Literal["auto", "sms", "email"] = "auto"
    urgency: Literal["normal", "urgent"] = "normal"
    related: Related | None = None


class TemplateIn(_In):
    channel: Literal["sms", "email", "any"]
    subject: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=1, max_length=2000)
