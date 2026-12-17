"""pharmacy-mcp tools (06 2.2): REST mapping only. get_prescription -> ph2, check_stock -> ph9."""
from __future__ import annotations

import asyncio

from common import config
from common import logging as shlog
from common.http import ServiceClient
from common.mcp import ToolOutput, ToolSpec

VIA = "pharmacy_safety"
_CLIENT: dict = {"override": None}


def set_client(c: ServiceClient | None) -> None:
    """Tests inject a ServiceClient with httpx.MockTransport."""
    _CLIENT["override"] = c


def client() -> ServiceClient:
    return _CLIENT["override"] or ServiceClient(config.get("PHARMACY_URL", "http://localhost:8107"),
                                                name="pharmacy-service", agent_name=VIA)


def _hdrs() -> dict:
    return {"X-Via-Agent": VIA, "X-Agent-Name": VIA, "X-Correlation-Id": shlog.get_correlation_id() or ""}


async def get_prescription(caller, prescription_id: str):
    path = f"/v1/pharmacy/prescriptions/{prescription_id}"
    data = await asyncio.to_thread(lambda: client().get(path, token=caller.token or None, headers=_hdrs()))
    data.setdefault("warnings", [])
    return ToolOutput(data, {"kind": "record", "ref": prescription_id})


async def check_stock(caller, drug_id: str, quantity: int | None = None):
    params = {"quantity": quantity} if quantity else None
    data = await asyncio.to_thread(lambda: client().get(f"/v1/stock/{drug_id}", params=params,
                                                        token=caller.token or None, headers=_hdrs()))
    return ToolOutput(data, {"kind": "record", "ref": drug_id})


TOOLS = [
    (ToolSpec(name="get_prescription", roles=["pharmacist", "doctor"], service_scope="pharmacy:rx:read",
              endpoint="ph2", description="Prescription queue item with deterministic warnings"), get_prescription),
    (ToolSpec(name="check_stock", roles=["pharmacist", "doctor", "nurse"], service_scope="pharmacy:stock:read",
              endpoint="ph9", description="Stock of one drug, optionally for a quantity"), check_stock),
]
