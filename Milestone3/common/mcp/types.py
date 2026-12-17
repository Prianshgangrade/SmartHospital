"""Shared MCP tool types (06 1.3 Caller, 1.5 ToolResult, A2 envelope)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Role = Literal["patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist", "billing_officer",
               "administrator", "service"]


class Caller(BaseModel):
    """Identity of the end user (from the validated JWT). `token` is forwarded as the bearer; never logged."""
    sub: str
    role: Role
    patient_id: str | None = None
    doctor_id: str | None = None
    scopes: list[str] = Field(default_factory=list)
    token: str = ""


class ToolError(BaseModel):
    code: str
    message: str
    status: int
    details: dict | None = None


class ToolResult(BaseModel):
    ok: bool
    data: dict | list | None = None
    error: ToolError | None = None
    meta: dict = Field(default_factory=dict)


def ok_envelope(data: Any, meta: dict) -> dict:
    return {"ok": True, "data": data, "meta": meta}


def err_envelope(code: str, message: str, status: int, details: dict | None, meta: dict) -> dict:
    return {"ok": False, "error": {"code": code, "message": message, "status": status, "details": details}, "meta": meta}
