from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from common import metrics
from common.db import utcnow
from common.errors import NotFoundError
from common.testing import auth_headers, make_test_app
from services.appointment.app import clients
from services.appointment.app.api import router


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeDoctorStaff:
    """In-memory stand-in for doctor_staff (R1)."""

    def __init__(self):
        base = (utcnow() + timedelta(days=2)).replace(hour=5, minute=0, second=0, microsecond=0)
        self.slots = {}
        self.doctors = {"D-1": {"doctor_id": "D-1", "department_id": "DEP-1", "department_code": "DERM"},
                        "D-2": {"doctor_id": "D-2", "department_id": "DEP-1", "department_code": "DERM"}}
        for i in range(1, 7):
            self.add(f"SL-{i}", "D-1", base + timedelta(minutes=30 * i))
        self.add("SL-20", "D-2", base + timedelta(hours=3))
        self.add("SL-30", "D-3", base + timedelta(hours=4), dept="DEP-2")

    def add(self, sid, doc, start, dept="DEP-1", status="free"):
        self.slots[sid] = {"slot_id": sid, "doctor_id": doc, "doctor_name": "Dr " + doc, "department_id": dept,
                           "department_name": "Dept", "department_code": "DERM" if dept == "DEP-1" else "CARD",
                           "start": iso(start), "end": iso(start + timedelta(minutes=30)), "status": status,
                           "block_reason": None}

    # DoctorStaffClient interface
    def get_slot(self, slot_id):
        if slot_id not in self.slots:
            raise NotFoundError("slot not found")
        return self.slots[slot_id]

    def get_doctor(self, doctor_id):
        if doctor_id not in self.doctors:
            raise NotFoundError("doctor not found")
        return self.doctors[doctor_id]

    def list_slots(self, params):
        items = [s for s in self.slots.values() if s["status"] == params.get("status", "free")
                 and (not params.get("department_id") or s["department_id"] == params["department_id"])
                 and (not params.get("doctor_id") or s["doctor_id"] == params["doctor_id"])]
        return {"items": items, "page": 1, "page_size": 200, "total": len(items)}


@pytest.fixture
def ds(monkeypatch):
    fake = FakeDoctorStaff()
    monkeypatch.setattr(clients, "get_doctor_client", lambda: fake)
    return fake


@pytest.fixture
def app(ds):
    metrics.reset_totals()
    return make_test_app("appointment-service", [router])


@pytest.fixture
def client(app):
    return TestClient(app)


def H(role, patient_id=None, key=None, **extra):
    h = auth_headers(role, patient_id)
    if key:
        h["Idempotency-Key"] = key
    h.update(extra)
    return h


@pytest.fixture
def book(client):
    n = {"i": 0}

    def _book(slot="SL-1", patient="P-1001", role="receptionist", **hdr):
        n["i"] += 1
        pid = patient if role != "patient" else patient
        return client.post("/v1/appointments", json={"patient_id": pid, "slot_id": slot, "reason": "rash"},
                           headers=H(role, patient if role == "patient" else None, key=f"k-{n['i']}-{slot}-{patient}",
                                     **hdr))
    return _book
