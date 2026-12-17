from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from common.events.envelope import build_envelope
from common.testing import auth_headers, make_test_app
from services.doctor_staff.app import (
    logic,
    models,  # noqa: F401
)
from services.doctor_staff.app.api import router
from services.doctor_staff.app.consumers import make_consumer
from services.doctor_staff.app.seed import seed

AD = lambda: auth_headers("administrator")  # noqa: E731


@pytest.fixture
def app():
    return make_test_app("doctor-staff-service", [router], [make_consumer()])


@pytest.fixture
def client(app):
    with app.state.session_factory() as s:
        seed(s)
    return TestClient(app)


def tomorrow():
    return (logic.now_utc() + timedelta(days=1)).date()


def test_logic_windows_and_generation():
    assert logic.validate_windows([{"weekday": 0, "start": "09:00", "end": "13:00"}]) is None
    assert logic.validate_windows([{"weekday": 0, "start": "09:00", "end": "13:00"},
                                   {"weekday": 0, "start": "12:00", "end": "14:00"}]) == "windows overlap"
    assert logic.validate_windows([{"weekday": 0, "start": "13:00", "end": "13:00"}])
    d = tomorrow()
    slots = logic.generate_for_date(d, [{"weekday": d.weekday(), "start": "09:00", "end": "13:00"}], 30)
    assert len(slots) == 8 and slots[0][0].hour == 3 and slots[0][0].minute == 30  # 09:00 IST = 03:30Z


def test_departments_and_doctors(client):
    items = client.get("/v1/departments", headers=auth_headers("patient", "P-1")).json()
    assert items["total"] == 8 and items["items"][0]["name"] == "Cardiology"
    assert client.post("/v1/departments", json={"name": "Oncology"}, headers=auth_headers("doctor")).status_code == 403
    r = client.post("/v1/departments", json={"name": "Oncology"}, headers=AD())
    assert r.status_code == 201
    assert client.post("/v1/departments", json={"name": "Oncology"}, headers=AD()).status_code == 409
    assert client.put(f"/v1/departments/{r.json()['department_id']}", json={"active": False}, headers=AD()).json()["active"] is False
    assert client.put("/v1/departments/DEP-NOPE", json={"active": False}, headers=AD()).status_code == 404
    docs = client.get("/v1/doctors?department_id=DEP-0002", headers=auth_headers("doctor")).json()
    assert docs["total"] == 2 and docs["items"][0]["email"] is None
    rc = client.get("/v1/doctors?department_id=DEP-0002", headers=auth_headers("receptionist")).json()
    assert rc["items"][0]["email"] is not None
    assert client.get("/v1/doctors/D-1005", headers=auth_headers("patient", "P-1")).json()["department_name"] == "Dermatology"
    assert client.get("/v1/doctors/D-9999", headers=AD()).status_code == 404
    new = {"full_name": "Dr. Test Doc", "department_id": "DEP-0001", "specialty": "GP", "user_sub": "U-TEST0001"}
    assert client.post("/v1/doctors", json=new, headers=AD()).status_code == 201
    assert client.post("/v1/doctors", json=new, headers=AD()).status_code == 409
    assert client.post("/v1/doctors", json={**new, "department_id": "DEP-NOPE"}, headers=AD()).status_code == 404
    assert client.put("/v1/doctors/D-1001", json={"specialty": "Internal"}, headers=AD()).json()["specialty"] == "Internal"


def test_contact_scope(client):
    assert client.get("/v1/doctors/D-1001/contact", headers=AD()).json()["email"].endswith("example.org")
    assert client.get("/v1/doctors/D-1001/contact", headers=auth_headers("receptionist")).status_code == 403
    assert client.get("/v1/doctors/D-1001/contact", headers=auth_headers("service", scope="staff:contact:read")).status_code == 200
    assert client.get("/v1/doctors/D-1001/contact").status_code == 401


def test_availability_replace_and_validate(client):
    w = client.get("/v1/doctors/D-1005/availability", headers=auth_headers("nurse")).json()
    assert len(w["windows"]) == 7
    bad = {"windows": [{"weekday": 1, "start": "09:00", "end": "12:00"}, {"weekday": 1, "start": "11:00", "end": "13:00"}]}
    r = client.put("/v1/doctors/D-1005/availability", json=bad, headers=AD())
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"
    ok = {"windows": [{"weekday": 1, "start": "10:00", "end": "11:00"}]}
    assert client.put("/v1/doctors/D-1005/availability", json=ok, headers=AD()).json()["windows"] == ok["windows"]
    assert client.put("/v1/doctors/D-NOPE/availability", json=ok, headers=AD()).status_code == 404


def test_slots_generated_from_availability_and_idempotent(client, app):
    d = tomorrow()
    r = client.get(f"/v1/slots?doctor_id=D-1005&date={d}", headers=auth_headers("patient", "P-1"))
    assert r.status_code == 200 and r.json()["total"] == 8  # DOC_DERM_1 every day 09:00-13:00 local
    first = r.json()["items"][0]
    assert first["status"] == "free" and first["doctor_name"].startswith("Dr.") and first["department_name"] == "Dermatology"
    created = client.post("/v1/slots/generate", json={"doctor_id": "D-1005", "from": str(d), "to": str(d)}, headers=AD())
    assert created.json()["created"] == 0 and created.json()["skipped"] >= 8
    assert client.post("/v1/slots/generate", json={"from": str(d), "to": str(d + timedelta(days=40))}, headers=AD()).status_code == 422
    # filters required
    assert client.get("/v1/slots?doctor_id=D-1005", headers=AD()).status_code == 400
    assert client.get(f"/v1/slots?date={d}", headers=AD()).status_code == 400
    assert client.get(f"/v1/doctors/D-1005/slots?date={d}", headers=AD()).json()["total"] == 8
    assert client.get(f"/v1/slots/{first['slot_id']}", headers=AD()).json()["slot_id"] == first["slot_id"]
    assert client.get("/v1/slots/SL-NOPE", headers=AD()).status_code == 404


def test_block_unblock_and_manual_slot(client):
    d = tomorrow()
    sid = client.get(f"/v1/slots?doctor_id=D-1005&date={d}", headers=AD()).json()["items"][0]["slot_id"]
    r = client.post(f"/v1/slots/{sid}/block", json={"reason": "clinic closed"}, headers=AD())
    assert r.status_code == 200 and r.json()["status"] == "blocked" and r.json()["block_reason"] == "clinic closed"
    assert client.get(f"/v1/slots?doctor_id=D-1005&date={d}", headers=AD()).json()["total"] == 7
    assert client.get(f"/v1/slots?doctor_id=D-1005&date={d}&status=blocked", headers=AD()).json()["total"] == 1
    # patient is forced to status=free
    assert client.get(f"/v1/slots?doctor_id=D-1005&date={d}&status=blocked", headers=auth_headers("patient", "P-1")).json()["total"] == 7
    assert client.post(f"/v1/slots/{sid}/block", json={"reason": "x"}, headers=AD()).status_code == 409
    assert client.post(f"/v1/slots/{sid}/block", json={"reason": "x"}, headers=auth_headers("receptionist")).status_code == 403
    assert client.post(f"/v1/slots/{sid}/unblock", headers=AD()).json()["status"] == "free"
    assert client.post(f"/v1/slots/{sid}/unblock", headers=AD()).status_code == 409
    start = (logic.now_utc() + timedelta(days=3)).replace(hour=20, minute=0, second=0, microsecond=0)
    body = {"doctor_id": "D-1001", "start": start.isoformat() + "Z", "end": (start + timedelta(minutes=30)).isoformat() + "Z"}
    assert client.post("/v1/slots", json=body, headers=AD()).status_code == 201
    assert client.post("/v1/slots", json=body, headers=AD()).status_code == 409
    past = {**body, "start": "2020-01-01T00:00:00Z", "end": "2020-01-01T00:30:00Z"}
    assert client.post("/v1/slots", json=past, headers=AD()).status_code == 422


def test_slot_mirror_consumer_idempotent_and_ordered(client, app):
    d = tomorrow()
    sid = client.get(f"/v1/slots?doctor_id=D-1005&date={d}", headers=AD()).json()["items"][1]["slot_id"]
    bus, cons = app.state.bus, app.state.consumers[0]

    def pub(et, data, at):
        env = build_envelope(et, data, producer="appointment-service", patient_ref="p_0123456789ab", occurred_at=at)
        bus.publish("appointment-events", env)
        return env

    data = {"appointment_id": "A-1", "patient_id": "P-1001", "doctor_id": "D-1005", "department_id": "DEP-0002",
            "slot_id": sid, "slot_start": "2030-01-01T04:00:00Z", "slot_end": "2030-01-01T04:30:00Z", "channel": "portal"}
    booked = pub("AppointmentBooked", data, "2026-12-17T09:00:00Z")
    bus.publish("appointment-events", booked)  # duplicate delivery
    cons.poll_once()
    assert client.get(f"/v1/slots/{sid}", headers=AD()).json()["status"] == "booked"
    pub("AppointmentCancelled", {k: data[k] for k in data if k != "channel"} | {
        "cancelled_by_role": "patient", "reason_code": "patient_request"}, "2026-12-17T10:00:00Z")
    cons.poll_once()
    assert client.get(f"/v1/slots/{sid}", headers=AD()).json()["status"] == "free"
    pub("AppointmentBooked", data, "2026-12-17T09:30:00Z")  # stale (older than the cancel)
    cons.poll_once()
    assert client.get(f"/v1/slots/{sid}", headers=AD()).json()["status"] == "free"
