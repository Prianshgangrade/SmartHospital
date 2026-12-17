"""Contact lookup (R2 patient, R3 doctor_staff) via common.http; replaceable in tests with set_resolver()."""
from __future__ import annotations

from common import auth, config
from common.http import ServiceClient


class ContactResolver:
    def __init__(self) -> None:
        self._patient: ServiceClient | None = None
        self._staff: ServiceClient | None = None

    def _tok(self, scope: str) -> str | None:
        try:
            return auth.issue_token("service", config.service_name(), scope=[scope])
        except Exception:
            return None

    def patient(self, patient_id: str) -> dict:
        if self._patient is None:
            self._patient = ServiceClient(config.get("PATIENT_URL", "http://localhost:8102"), "patient-service",
                                          scopes=["patient:contact:read"])
        return self._patient.get(f"/v1/patients/{patient_id}/contact", token=self._tok("patient:contact:read"))

    def doctor(self, doctor_id: str) -> dict:
        if self._staff is None:
            self._staff = ServiceClient(config.get("DOCTOR_STAFF_URL", "http://localhost:8103"),
                                        "doctor-staff-service", scopes=["staff:contact:read"])
        return self._staff.get(f"/v1/doctors/{doctor_id}/contact", token=self._tok("staff:contact:read"))


_resolver = ContactResolver()


def get_resolver():
    return _resolver


def set_resolver(r) -> None:
    global _resolver
    _resolver = r
