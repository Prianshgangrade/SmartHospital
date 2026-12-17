"""Outbound REST (R4: billing -> patient insurance)."""
from __future__ import annotations

from common import config
from common.errors import NotFoundError
from common.http import ServiceClient

_client: ServiceClient | None = None


def get_insurance(patient_id: str) -> dict | None:
    """Insurance of the patient or None when none is on file. Raises DEP_* errors when patient-service is down."""
    global _client
    if _client is None:
        _client = ServiceClient(config.get("PATIENT_URL", "http://localhost:8102"), name="patient-service",
                                scopes=["patient:insurance:read"])
    try:
        return _client.get(f"/v1/patients/{patient_id}/insurance")
    except NotFoundError:
        return None
