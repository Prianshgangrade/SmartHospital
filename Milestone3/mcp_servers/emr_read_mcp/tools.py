"""emr-read-mcp tools (06 2.2): get_vitals->em6, get_allergies->em12, get_encounter->em3, get_orders->em15,
get_results->em16, create_triage_note->em7, save_summary_draft->em21 (draft only)."""

from typing import Literal

from pydantic import BaseModel, Field

from common.errors import AppError
from common.mcp import ToolOutput, ToolSpec
from mcp_servers.backend import client, idem_key, rest


def _emr():
    return client("EMR_URL", "http://localhost:8105", "emr-service")


def _items(d) -> dict:
    items = d.get("items", []) if isinstance(d, dict) else (d or [])
    return {"items": items, "total": d.get("total", len(items)) if isinstance(d, dict) else len(items)}


async def get_vitals(caller, patient_id: str, encounter_id: str | None = None, limit: int = 10):
    if not 1 <= limit <= 50:
        raise AppError("limit out of range", code="VALIDATION_ERROR")
    d = await rest(_emr(), "GET", "/v1/vitals", caller,
                   params={"patient_id": patient_id, "encounter_id": encounter_id, "limit": limit})
    return {"items": d.get("items", []) if isinstance(d, dict) else d}


async def get_allergies(caller, patient_id: str, status: Literal["active", "inactive"] = "active"):
    d = await rest(_emr(), "GET", "/v1/allergies", caller, params={"patient_id": patient_id, "status": status})
    return {"items": d.get("items", []) if isinstance(d, dict) else d}


async def get_encounter(caller, encounter_id: str):
    d = await rest(_emr(), "GET", f"/v1/encounters/{encounter_id}", caller)
    return ToolOutput(d, {"kind": "record", "ref": f"encounter:{encounter_id}"})


async def get_orders(caller, patient_id: str | None = None, encounter_id: str | None = None, status: str | None = None):
    if not (patient_id or encounter_id):
        raise AppError("patient_id or encounter_id is required", code="VALIDATION_ERROR")
    d = await rest(_emr(), "GET", "/v1/orders", caller,
                   params={"patient_id": patient_id, "encounter_id": encounter_id,
                           "status": status.lower() if status else None, "page_size": 50})
    return _items(d)


async def get_results(caller, encounter_id: str | None = None, patient_id: str | None = None,
                      order_id: str | None = None):
    if not (encounter_id or patient_id or order_id):
        raise AppError("one of encounter_id, patient_id, order_id is required", code="VALIDATION_ERROR")
    d = await rest(_emr(), "GET", "/v1/results", caller,
                   params={"encounter_id": encounter_id, "patient_id": patient_id, "order_id": order_id})
    return _items(d)


async def create_triage_note(caller, encounter_id: str, text: str = Field(min_length=1, max_length=2000)):
    return await rest(_emr(), "POST", f"/v1/encounters/{encounter_id}/notes", caller,
                      body={"kind": "triage", "text": text},
                      idem=idem_key("create_triage_note", {"encounter_id": encounter_id, "text": text}))


class StatementIn(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    source_refs: list[dict] = Field(min_length=1)


async def save_summary_draft(caller, encounter_id: str, kind: Literal["encounter_summary", "discharge_summary"],
                             text: str = Field(min_length=1, max_length=8000),
                             statements: list[StatementIn] = Field(min_length=1, max_length=40),
                             status: str = "DRAFT"):
    if str(status).upper() != "DRAFT":
        raise AppError("only status DRAFT may be saved", {"fields": ["status"]}, code="VALIDATION_ERROR")
    sts = [s if isinstance(s, dict) else s.model_dump() for s in statements]
    if any(not s.get("source_refs") for s in sts):
        raise AppError("every statement needs a source", {"rule": "ungrounded", "stage": "tool"}, code="GUARDRAIL_BLOCKED")
    body = {"kind": kind, "text": text, "statements": sts}
    return await rest(_emr(), "POST", f"/v1/encounters/{encounter_id}/summary-drafts", caller, body=body,
                      idem=idem_key("save_summary_draft", {"encounter_id": encounter_id, **body}))


SPECS = [
    (ToolSpec(name="get_vitals", roles=["nurse", "doctor"], service_scope="emr:read", endpoint="em6"), get_vitals),
    (ToolSpec(name="get_allergies", roles=["nurse", "doctor", "pharmacist"], service_scope="emr:read", endpoint="em12"),
     get_allergies),
    (ToolSpec(name="get_encounter", roles=["doctor"], service_scope="emr:read", endpoint="em3",
              description="Full encounter (allergies first)."), get_encounter),
    (ToolSpec(name="get_orders", roles=["doctor"], service_scope="emr:read", endpoint="em15"), get_orders),
    (ToolSpec(name="get_results", roles=["doctor"], service_scope="emr:read", endpoint="em16"), get_results),
    (ToolSpec(name="create_triage_note", roles=["nurse"], write=True, endpoint="em7"), create_triage_note),
    (ToolSpec(name="save_summary_draft", roles=["doctor"], service_scope="emr:draft:write", write=True, endpoint="em21",
              description="Save an AI draft (status DRAFT only)."), save_summary_draft),
]
