"""billing-mcp tools (06 2.2): get_invoice -> bl8, get_charges -> bl3, precheck_claim -> bl13 (never submits a claim)."""
from __future__ import annotations

import asyncio
import json
import uuid

from common import config
from common import logging as shlog
from common.errors import AppError
from common.http import ServiceClient
from common.mcp import ToolOutput, ToolSpec

VIA = "billing_insurance"
_CLIENT: dict = {"override": None}


def set_client(c: ServiceClient | None) -> None:
    _CLIENT["override"] = c


def client() -> ServiceClient:
    return _CLIENT["override"] or ServiceClient(config.get("BILLING_URL", "http://localhost:8108"),
                                                name="billing-service", agent_name=VIA)


def _hdrs(extra: dict | None = None) -> dict:
    h = {"X-Via-Agent": VIA, "X-Agent-Name": VIA, "X-Correlation-Id": shlog.get_correlation_id() or ""}
    h.update(extra or {})
    return h


async def get_invoice(caller, invoice_id: str):
    data = await asyncio.to_thread(lambda: client().get(f"/v1/invoices/{invoice_id}", token=caller.token or None,
                                                        headers=_hdrs()))
    return ToolOutput(data, {"kind": "record", "ref": invoice_id})


async def get_charges(caller, invoice_id: str | None = None, encounter_id: str | None = None,
                      admission_id: str | None = None, patient_id: str | None = None):
    params = {k: v for k, v in (("invoice_id", invoice_id), ("encounter_id", encounter_id),
                                ("admission_id", admission_id), ("patient_id", patient_id)) if v}
    if not params:
        raise AppError("one of invoice_id, encounter_id, admission_id, patient_id is required",
                       code="VALIDATION_ERROR")
    params["page_size"] = 100
    data = await asyncio.to_thread(lambda: client().get("/v1/charges", params=params, token=caller.token or None,
                                                        headers=_hdrs()))
    items = data.get("items", []) if isinstance(data, dict) else data
    total = data.get("total", len(items)) if isinstance(data, dict) else len(items)
    return {"items": items, "total": total}


async def precheck_claim(caller, invoice_id: str):
    cid = shlog.get_correlation_id() or ""
    key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{cid}:precheck_claim:{json.dumps({'invoice_id': invoice_id}, sort_keys=True)}"))
    data = await asyncio.to_thread(lambda: client().post("/v1/claims/precheck", json={"invoice_id": invoice_id},
                                                         token=caller.token or None,
                                                         headers=_hdrs({"Idempotency-Key": key})))
    return ToolOutput(data, {"kind": "record", "ref": data.get("precheck_id") if isinstance(data, dict) else None})


TOOLS = [
    (ToolSpec(name="get_invoice", roles=["billing_officer"], service_scope="billing:read", endpoint="bl8",
              description="One invoice with lines"), get_invoice),
    (ToolSpec(name="get_charges", roles=["billing_officer"], service_scope="billing:read", endpoint="bl3",
              description="Charges behind an invoice or account"), get_charges),
    (ToolSpec(name="precheck_claim", roles=["billing_officer"], service_scope="billing:claim:precheck", write=True,
              endpoint="bl13", description="Run the deterministic claim pre-check (stores it, never submits)"),
     precheck_claim),
]
