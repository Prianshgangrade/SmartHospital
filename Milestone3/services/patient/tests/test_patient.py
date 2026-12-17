import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from common.db import Outbox
from common.testing import auth_headers, make_test_app
from services.patient.app import models  # noqa: F401
from services.patient.app.api import router
from services.patient.app.logic import dup_key, name_key, phone_key
from services.patient.app.seed import seed

BODY = {"full_name": "Asha Verma", "date_of_birth": "1990-04-12", "sex": "female", "phone": "+919800000101",
        "email": "asha.verma@example.test", "consent": {"data_processing": True},
        "insurance": {"provider": "MockCare", "policy_number": "MC-100234", "valid_to": "2027-12-31"}}
RC = lambda: auth_headers("receptionist")  # noqa: E731


@pytest.fixture
def app():
    return make_test_app("patient-service", [router])


@pytest.fixture
def client(app):
    return TestClient(app)


def test_normalisation():
    assert name_key("  Meera   IYER ") == "meera iyer" and name_key("José O'Neil") == "jose oneil"
    assert phone_key("+91 98765-43210") == phone_key("09876543210") == "9876543210"
    assert dup_key("Meera  Iyer", __import__("datetime").date(1988, 3, 14), "09000012345").endswith("|9000012345")


def test_register_emits_event_and_audit(client, app):
    r = client.post("/v1/patients", json=BODY, headers=RC())
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["patient_id"].startswith("P-") and p["status"] == "active" and p["insurance"]["policy_number"] == "MC-100234"
    assert p["consent"]["ai_assistance"] is True and p["address"] is None
    with app.state.session_factory() as s:
        ev = s.scalars(select(Outbox)).all()
        assert [e.event_type for e in ev] == ["PatientRegistered"]
        assert "Asha" not in ev[0].payload_json and "9800" not in ev[0].payload_json
    app.state.relay.run_once()
    assert app.state.bus.pending_count("billing-service") == 1


def test_auth_401_403_400(client):
    assert client.post("/v1/patients", json=BODY).status_code == 401
    assert client.post("/v1/patients", json=BODY, headers=auth_headers("doctor")).status_code == 403
    r = client.post("/v1/patients", json={**BODY, "bogus": 1}, headers=RC())
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_consent_required(client):
    r = client.post("/v1/patients", json={**BODY, "consent": {"data_processing": False}}, headers=RC())
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"


def test_duplicate_detected_name_dob_phone(client):
    assert client.post("/v1/patients", json=BODY, headers=RC()).status_code == 201
    dup = {**BODY, "full_name": "asha  VERMA", "phone": "09800000101"}
    # phone normalisation: last 10 digits
    dup["phone"] = "+919800000101"
    r = client.post("/v1/patients", json=dup, headers=RC())
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_PATIENT"
    assert r.json()["error"]["details"][0]["field"] == "duplicate"
    # different phone is not a duplicate (05 4.2)
    assert client.post("/v1/patients", json={**BODY, "phone": "+919800000999"}, headers=RC()).status_code == 201
    # force_create overrides
    assert client.post("/v1/patients", json={**dup, "force_create": True}, headers=RC()).status_code == 201
    chk = client.post("/v1/patients/duplicate-check", headers=RC(), json={
        "full_name": "Asha Verma", "date_of_birth": "1990-04-12", "phone": "+919800000101"}).json()
    assert chk["has_duplicates"] and len(chk["duplicates"]) == 2 and chk["duplicates"][0]["match_fields"]


def test_search_get_views_and_scope(client):
    pid = client.post("/v1/patients", json=BODY, headers=RC()).json()["patient_id"]
    assert client.get("/v1/patients", headers=RC()).status_code == 400
    items = client.get("/v1/patients?q=ash", headers=RC()).json()
    assert items["total"] == 1 and items["items"][0]["phone"] == "+919800000101"
    doc = client.get("/v1/patients?q=ash", headers=auth_headers("doctor")).json()
    assert "phone" not in doc["items"][0]
    assert "insurance" in client.get(f"/v1/patients/{pid}", headers=RC()).json()
    assert "insurance" not in client.get(f"/v1/patients/{pid}", headers=auth_headers("doctor")).json()
    assert set(client.get(f"/v1/patients/{pid}", headers=auth_headers("pharmacist")).json()) == {
        "patient_id", "full_name", "date_of_birth", "sex"}
    assert client.get(f"/v1/patients/{pid}", headers=auth_headers("patient", pid)).status_code == 200
    assert client.get(f"/v1/patients/{pid}", headers=auth_headers("patient", "P-OTHER1")).status_code == 403
    assert client.get("/v1/patients/P-NOPE0000", headers=RC()).status_code == 404
    assert client.get("/v1/patients?q=ash", headers=auth_headers("patient", pid)).status_code == 403


def test_update_rules(client):
    pid = client.post("/v1/patients", json=BODY, headers=RC()).json()["patient_id"]
    pat = auth_headers("patient", pid)
    r = client.put(f"/v1/patients/{pid}", json={"email": "new@example.test"}, headers=pat)
    assert r.status_code == 200 and r.json()["email"] == "new@example.test"
    assert client.put(f"/v1/patients/{pid}", json={"full_name": "Other Name"}, headers=pat).status_code == 403
    assert client.put(f"/v1/patients/{pid}", json={}, headers=pat).status_code == 400
    assert client.put(f"/v1/patients/{pid}", json={"full_name": "Asha V Verma"}, headers=RC()).json()["full_name"] == "Asha V Verma"
    assert client.put(f"/v1/patients/{pid}", json={"consent": {"data_processing": True}}, headers=RC()).status_code == 400


def test_consent_contact_insurance(client):
    pid = client.post("/v1/patients", json=BODY, headers=RC()).json()["patient_id"]
    pat = auth_headers("patient", pid)
    r = client.put(f"/v1/patients/{pid}/consent", json={"notifications": False}, headers=pat)
    assert r.status_code == 200 and r.json()["notifications"] is False and r.json()["data_processing"] is True
    assert client.put(f"/v1/patients/{pid}/consent", json={"data_processing": False}, headers=pat).status_code == 422
    assert client.get(f"/v1/patients/{pid}/consent", headers=auth_headers("doctor")).status_code == 200
    c = client.get(f"/v1/patients/{pid}/contact", headers=RC()).json()
    assert c["notifications_consent"] is False and c["phone"] == "+919800000101"
    assert client.get(f"/v1/patients/{pid}/contact", headers=auth_headers("doctor")).status_code == 403
    svc = auth_headers("service", scope="patient:contact:read")
    assert client.get(f"/v1/patients/{pid}/contact", headers=svc).status_code == 200
    assert client.get(f"/v1/patients/{pid}/insurance", headers=svc).status_code == 403
    assert client.get(f"/v1/patients/{pid}/insurance", headers=auth_headers("billing_officer")).json()["provider"] == "MockCare"
    r = client.put(f"/v1/patients/{pid}/insurance", headers=RC(), json={"provider": "SynthCare", "policy_number": "POL-1"})
    assert r.json()["provider"] == "SynthCare" and r.json()["valid_to"] is None
    p2 = client.post("/v1/patients", json={**BODY, "phone": "+919800000555", "full_name": "No Ins", "insurance": None},
                     headers=RC()).json()["patient_id"]
    assert client.get(f"/v1/patients/{p2}/insurance", headers=RC()).status_code == 404


def test_audit_written_for_reads(client):
    pid = client.post("/v1/patients", json=BODY, headers=RC()).json()["patient_id"]
    client.get(f"/v1/patients/{pid}", headers=RC())
    rows = client.get("/v1/audit", headers=auth_headers("administrator")).json()
    assert rows["total"] >= 2 and any(r["action"] == "read" and r["patient_ref"].startswith("p_") for r in rows["items"])


def test_seed_idempotent(app):
    with app.state.session_factory() as s:
        fx = seed(s)
        n = len(s.scalars(select(Outbox)).all())
        assert fx["PAT_DUP_SOURCE"] == "P-1020" and n == 200
        seed(s)
        assert len(s.scalars(select(Outbox)).all()) == 200
