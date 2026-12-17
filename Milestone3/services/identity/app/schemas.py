"""Pydantic request bodies for identity (02 section 1). Unknown fields -> 400."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginIn(Strict):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)


class TokenIn(Strict):
    grant_type: str = Field(pattern="^client_credentials$")
    client_id: str = Field(min_length=1, max_length=64)
    client_secret: str = Field(min_length=1, max_length=256)
    scope: str | None = None


class UserCreateIn(Strict):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    role: str
    display_name: str = Field(min_length=1, max_length=120)
    patient_id: str | None = None
    doctor_id: str | None = None


class UserUpdateIn(Strict):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
