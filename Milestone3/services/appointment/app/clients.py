"""doctor_staff REST client (edge R1, caller's JWT forwarded). Tests monkeypatch `get_doctor_client`."""
from __future__ import annotations

from typing import Any

from common import config
from common.http import ServiceClient

_client: ServiceClient | None = None


class DoctorStaffClient:
    def __init__(self, sc: ServiceClient):
        self.sc = sc

    def get_slot(self, slot_id: str) -> dict:
        return self.sc.get(f"/v1/slots/{slot_id}")

    def get_doctor(self, doctor_id: str) -> dict:
        return self.sc.get(f"/v1/doctors/{doctor_id}")

    def list_slots(self, params: dict[str, Any]) -> dict:
        return self.sc.get("/v1/slots", params=params)


def get_doctor_client() -> DoctorStaffClient:
    global _client
    if _client is None:
        _client = ServiceClient(config.get("DOCTOR_STAFF_URL", "http://localhost:8103"), name="doctor-staff-service")
    return DoctorStaffClient(_client)
