import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from common.db import Outbox
from common.testing import auth_headers, make_test_app
from services.bed_ward.app import models  # noqa: F401
from services.bed_ward.app.api import router
from services.bed_ward.app.seed import seed

NURSE = lambda: auth_headers("nurse")  # noqa: E731
ADMIN = lambda: auth_headers("administrator")  # noqa: E731


@pytest.fixture
def ctx():
    app = make_test_app("bed-ward-service", [router])
    seed(app.state.session_factory)
    c = TestClient(app)
    yield c, app
    c.close()


def bed(c, label):
    r = c.get("/v1/beds", params={"page_size": 100}, headers=NURSE())
    return next(b for b in r.json()["items"] if b["label"] == label)


def admit(c, pid, label="GEN_A-B01"):
    return c.post("/v1/admissions", json={"patient_id": pid, "bed_id": bed(c, label)["bed_id"]}, headers=NURSE())


def events(app):
    with app.state.session_factory() as s:
        return [o.event_type for o in s.scalars(select(Outbox).order_by(Outbox.id))]


def test_seed_idempotent_and_wards_beds(ctx):
    c, app = ctx
    assert seed(app.state.session_factory)["created"] == 0
    r = c.get("/v1/wards", headers=auth_headers("doctor"))
    assert r.status_code == 200 and r.json()["total"] == 5 and r.json()["items"][0]["bed_count"] == 8
    assert c.get("/v1/beds", headers=auth_headers("patient", "P-1")).status_code == 403


def test_ward_and_bed_create_admin_only(ctx):
    c, _ = ctx
    assert c.post("/v1/wards", json={"name": "New", "ward_type": "icu"}, headers=NURSE()).status_code == 403
    r = c.post("/v1/wards", json={"name": "New", "ward_type": "icu"}, headers=ADMIN())
    assert r.status_code == 201 and r.json()["bed_count"] == 0
    assert c.post("/v1/wards", json={"name": "New", "ward_type": "icu"}, headers=ADMIN()).json()["error"]["code"] == "DB_CONFLICT"
    r = c.post("/v1/beds", json={"ward_id": r.json()["ward_id"], "label": "N-1"}, headers=ADMIN())
    assert r.status_code == 201 and r.json()["status"] == "available"
    assert c.post("/v1/beds", json={"ward_id": "W-nope", "label": "X"}, headers=ADMIN()).status_code == 404
    assert c.post("/v1/wards", json={"name": "Z", "ward_type": "icu", "x": 1}, headers=ADMIN()).status_code == 400


def test_admit_one_patient_per_bed(ctx):
    c, app = ctx
    r = admit(c, "P-1001")
    assert r.status_code == 201 and r.json()["status"] == "admitted"
    assert bed(c, "GEN_A-B01")["status"] == "occupied"
    r2 = admit(c, "P-1002")  # same bed
    assert r2.status_code == 409 and r2.json()["error"]["code"] == "BED_OCCUPIED"
    r3 = admit(c, "P-1001", "GEN_A-B02")  # patient already admitted
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "INVALID_STATE"
    assert events(app) == ["PatientAdmitted"]


def test_db_constraint_one_active_admission_per_bed(ctx):
    from sqlalchemy.exc import IntegrityError

    from services.bed_ward.app.models import Admission
    c, app = ctx
    r = admit(c, "P-1001").json()
    with app.state.session_factory() as s:
        s.add(Admission(patient_id="P-9", bed_id=r["bed_id"], ward_id=r["ward_id"], status="admitted"))
        with pytest.raises(IntegrityError):
            s.commit()


def test_transfer(ctx):
    c, _ = ctx
    a = admit(c, "P-1001").json()
    to = bed(c, "GEN_A-B02")["bed_id"]
    r = c.post(f"/v1/admissions/{a['admission_id']}/transfer", json={"to_bed_id": to}, headers=NURSE())
    assert r.status_code == 200 and r.json()["bed_id"] == to and len(r.json()["transfers"]) == 1
    assert bed(c, "GEN_A-B01")["status"] == "available" and bed(c, "GEN_A-B02")["status"] == "occupied"
    r = c.post(f"/v1/admissions/{a['admission_id']}/transfer", json={"to_bed_id": to}, headers=NURSE())
    assert r.json()["error"]["code"] == "BED_OCCUPIED"


def test_discharge_event_and_bed_freed(ctx):
    c, app = ctx
    a = admit(c, "P-1001").json()
    c.post(f"/v1/admissions/{a['admission_id']}/transfer", json={"to_bed_id": bed(c, "ICU-B01")["bed_id"]},
           headers=NURSE())
    r = c.post(f"/v1/admissions/{a['admission_id']}/discharge", headers=NURSE())
    assert r.status_code == 200 and r.json()["status"] == "discharged" and r.json()["discharge_type"] == "routine"
    assert bed(c, "ICU-B01")["status"] == "available"
    with app.state.session_factory() as s:
        import json
        o = s.scalars(select(Outbox).where(Outbox.event_type == "PatientDischarged")).one()
        d = json.loads(o.payload_json)["data"]
        assert [x["ward_type"] for x in d["stays"]] == ["general", "icu"]
        assert d["stays"][0]["from"] == d["admitted_at"] and d["stays"][-1]["to"] == d["discharged_at"]
    again = c.post(f"/v1/admissions/{a['admission_id']}/discharge", headers=NURSE())
    assert again.json()["error"]["code"] == "INVALID_STATE"


def test_cancel(ctx):
    c, app = ctx
    a = admit(c, "P-1001").json()
    assert c.post(f"/v1/admissions/{a['admission_id']}/cancel", json={}, headers=NURSE()).status_code == 400
    r = c.post(f"/v1/admissions/{a['admission_id']}/cancel", json={"reason": "entered_in_error"}, headers=NURSE())
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert bed(c, "GEN_A-B01")["status"] == "available"
    assert "AdmissionCancelled" in events(app)
    b = admit(c, "P-1002").json()
    c.post(f"/v1/admissions/{b['admission_id']}/discharge", headers=NURSE())
    r = c.post(f"/v1/admissions/{b['admission_id']}/cancel", json={"reason": "x"}, headers=NURSE())
    assert r.status_code == 409 and r.json()["error"]["code"] == "ADMISSION_NOT_CANCELLABLE"


def test_bed_update_and_occupied_guard(ctx):
    c, _ = ctx
    b = bed(c, "GEN_A-B03")
    r = c.put(f"/v1/beds/{b['bed_id']}", json={"status": "maintenance"}, headers=NURSE())
    assert r.status_code == 200 and r.json()["status"] == "maintenance"
    assert c.put(f"/v1/beds/{b['bed_id']}", json={"status": "occupied"}, headers=NURSE()).status_code == 400
    assert admit(c, "P-1", "GEN_A-B03").json()["error"]["code"] == "BED_OCCUPIED"
    admit(c, "P-2", "GEN_A-B04")
    occ = bed(c, "GEN_A-B04")
    r = c.put(f"/v1/beds/{occ['bed_id']}", json={"status": "cleaning"}, headers=NURSE())
    assert r.json()["error"]["code"] == "BED_OCCUPIED"
    assert c.put("/v1/beds/B-nope", json={"status": "cleaning"}, headers=NURSE()).status_code == 404


def test_occupancy_and_roles(ctx):
    c, _ = ctx
    for i in range(7):
        admit(c, f"P-{i}", f"ICU-B0{i + 1}")
    r = c.get("/v1/beds/occupancy", headers=auth_headers("receptionist"))
    d = r.json()
    assert r.status_code == 200 and d["total_beds"] == 40 and d["occupied"] == 7
    icu = next(w for w in d["wards"] if w["ward_type"] == "icu")
    assert icu["occupancy_ratio"] == 0.875 and "patient_id" not in str(d)
    sv = auth_headers("service", scope="ops:read")
    assert c.get("/v1/beds/occupancy", headers=sv).status_code == 200
    assert c.get("/v1/beds/occupancy", headers=auth_headers("pharmacist")).status_code == 403
    # receptionist: no admission_id on beds
    rb = c.get("/v1/beds", headers=auth_headers("receptionist")).json()["items"][0]
    assert "admission_id" not in rb


def test_admission_reads_and_audit(ctx):
    c, app = ctx
    a = admit(c, "P-1001").json()
    r = c.get(f"/v1/admissions/{a['admission_id']}", headers=auth_headers("doctor"))
    assert r.status_code == 200 and r.json()["patient_id"] == "P-1001"
    assert c.get("/v1/admissions/ADM-nope", headers=auth_headers("doctor")).status_code == 404
    r = c.get("/v1/admissions", params={"patient_id": "P-1001", "status": "admitted"}, headers=ADMIN())
    assert r.json()["total"] == 1
    r = c.get("/v1/audit", headers=ADMIN())
    assert r.status_code == 200 and r.json()["total"] >= 3
