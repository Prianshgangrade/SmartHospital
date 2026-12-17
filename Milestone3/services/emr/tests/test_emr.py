
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from common.db import AuditLog, make_engine
from common.events.bus import InMemoryBus
from common.events.envelope import build_envelope
from common.testing import auth_headers
from services.emr.app import consumers
from services.emr.app import models as m
from services.emr.app.main import build_app

PID = "P-1001"


@pytest.fixture
def ctx():
    bus = InMemoryBus()
    app = build_app(engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    return TestClient(app), app, bus


def H(role, **kw):
    return auth_headers(role, **kw)


def mk_enc(c, **body):
    r = c.post("/v1/encounters", json={"patient_id": PID, **body}, headers=H("doctor", doctor_id="D-17"))
    assert r.status_code == 201, r.text
    return r.json()


def test_encounter_create_get_list_and_allergy_alert(ctx):
    c, app, _ = ctx
    r = c.post(f"/v1/patients/{PID}/allergies", headers=H("nurse"),
               json={"substance": "Penicillin", "drug_class": "PENICILLIN", "reaction": "rash", "severity": "severe"})
    assert r.status_code == 201
    e = mk_enc(c, appointment_id="A-1", chief_complaint="cough")
    assert e["doctor_id"] == "D-17" and e["allergy_alert"] is True and e["allergies"][0]["substance"] == "Penicillin"
    assert c.post("/v1/encounters", json={"patient_id": PID, "appointment_id": "A-1"},
                  headers=H("doctor", doctor_id="D-17")).json()["error"]["code"] == "INVALID_STATE"
    g = c.get(f"/v1/encounters/{e['encounter_id']}", headers=H("nurse")).json()
    assert g["allergy_alert"] and g["vitals"] == []
    lst = c.get("/v1/encounters", params={"patient_id": PID}, headers=H("doctor")).json()
    assert lst["total"] == 1 and lst["items"][0]["notes"] is None and lst["items"][0]["allergy_alert"] is True
    assert c.get("/v1/encounters", headers=H("receptionist")).status_code == 403
    assert c.get("/v1/encounters/E-nope", headers=H("doctor")).json()["error"]["code"] == "NOT_FOUND"
    with app.state.session_factory() as s:  # audit rows written
        assert s.scalars(select(AuditLog).where(AuditLog.resource_type == "encounter")).first() is not None


def test_vitals_and_list(ctx):
    c, _, _ = ctx
    e = mk_enc(c)
    v = {"temperature_c": 37.0, "pulse_bpm": 80, "systolic_bp": 120, "diastolic_bp": 80, "spo2_pct": 98,
         "respiratory_rate": 16}
    assert c.post(f"/v1/encounters/{e['encounter_id']}/vitals", json=v, headers=H("nurse")).status_code == 201
    assert c.post(f"/v1/encounters/{e['encounter_id']}/vitals", json={**v, "pulse_bpm": 5},
                  headers=H("nurse")).status_code == 400
    items = c.get("/v1/vitals", params={"patient_id": PID}, headers=H("doctor")).json()["items"]
    assert len(items) == 1 and items[0]["spo2_pct"] == 98
    assert c.get("/v1/vitals", headers=H("doctor")).status_code == 400


def test_notes_amendment_history_and_nurse_rules(ctx):
    c, _, _ = ctx
    e = mk_enc(c)
    eid = e["encounter_id"]
    n = c.post(f"/v1/encounters/{eid}/notes", json={"kind": "progress", "text": "first"}, headers=H("doctor")).json()
    assert n["version"] == 1 and n["ai_generated"] is False
    assert c.post(f"/v1/encounters/{eid}/notes", json={"kind": "progress", "text": "x"},
                  headers=H("nurse")).status_code == 403
    nn = c.post(f"/v1/encounters/{eid}/notes", json={"kind": "nursing", "text": "n1"}, headers=H("nurse", sub="nu1")).json()
    a = c.post(f"/v1/notes/{n['note_id']}/amend", json={"text": "second", "reason": "typo"}, headers=H("doctor"))
    assert a.status_code == 201 and a.json()["version"] == 2 and a.json()["amends_version"] == 1
    h = c.get(f"/v1/notes/{n['note_id']}/history", headers=H("doctor")).json()
    assert [v["text"] for v in h["versions"]] == ["first", "second"]
    assert c.post(f"/v1/notes/{n['note_id']}/amend", json={"text": "z", "reason": "r"},
                  headers=H("nurse")).status_code == 403
    assert c.post(f"/v1/notes/{nn['note_id']}/amend", json={"text": "z", "reason": "r"},
                  headers=H("nurse", sub="nu1")).status_code == 201
    cur = c.get(f"/v1/encounters/{eid}", headers=H("doctor")).json()["notes"]
    assert sorted(x["text"] for x in cur) == ["second", "z"]
    ai = c.post(f"/v1/encounters/{eid}/notes", json={"kind": "triage", "text": "t"},
                headers={**H("doctor"), "X-Via-Agent": "triage"}).json()
    assert ai["ai_generated"] is True


def test_diagnosis_close_rules_and_event(ctx):
    c, app, bus = ctx
    e = mk_enc(c)
    eid = e["encounter_id"]
    r = c.post(f"/v1/encounters/{eid}/close", headers=H("doctor"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"
    assert c.post(f"/v1/encounters/{eid}/diagnoses", json={"code": "J06.9", "label": "URI"},
                  headers=H("doctor")).status_code == 201
    r = c.post(f"/v1/encounters/{eid}/close", headers=H("doctor"))
    assert r.status_code == 200 and r.json()["status"] == "closed"
    # writes on closed encounter -> 409
    assert c.post(f"/v1/encounters/{eid}/notes", json={"kind": "progress", "text": "x"},
                  headers=H("doctor")).json()["error"]["code"] == "INVALID_STATE"
    assert c.post(f"/v1/encounters/{eid}/close", headers=H("doctor")).status_code == 409
    app.state.relay.run_once()
    msgs = bus.receive("billing-service")
    assert [x.envelope["event_type"] for x in msgs] == ["EncounterClosed"]
    assert msgs[0].envelope["data"]["services"][0]["quantity"] == 1


def test_allergies_crud(ctx):
    c, _, _ = ctx
    a = c.post(f"/v1/patients/{PID}/allergies", headers=H("doctor"),
               json={"substance": "Latex", "reaction": "hives", "severity": "mild"}).json()
    assert c.get("/v1/allergies", params={"patient_id": PID}, headers=H("pharmacist")).json()["items"][0]["substance"] == "Latex"
    u = c.put(f"/v1/allergies/{a['allergy_id']}", json={"status": "inactive"}, headers=H("nurse")).json()
    assert u["status"] == "inactive"
    assert c.get("/v1/allergies", params={"patient_id": PID}, headers=H("doctor")).json()["items"] == []
    assert c.put("/v1/allergies/AL-nope", json={"status": "active"}, headers=H("doctor")).status_code == 404


def test_lab_order_publishes_event_and_validates(ctx):
    c, app, bus = ctx
    e = mk_enc(c)
    eid = e["encounter_id"]
    bad = c.post(f"/v1/encounters/{eid}/orders", json={"tests": ["NOPE"]}, headers=H("doctor", doctor_id="D-17"))
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "RULE_VIOLATION"
    r = c.post(f"/v1/encounters/{eid}/orders", json={"tests": ["K", "GLU"], "priority": "urgent"},
               headers=H("doctor", doctor_id="D-17"))
    assert r.status_code == 201 and r.json()["status"] == "ordered" and r.json()["doctor_id"] == "D-17"
    assert c.post(f"/v1/encounters/{eid}/orders", json={"tests": ["K"]}, headers=H("nurse")).status_code == 403
    app.state.relay.run_once()
    env = bus.receive("lab-service")[0].envelope
    assert env["event_type"] == "LabOrdered" and env["data"]["tests"] == ["K", "GLU"]
    assert env["patient_ref"].startswith("p_") and "name" not in env["data"]
    assert c.get("/v1/orders", params={"encounter_id": eid}, headers=H("nurse")).json()["total"] == 1


def test_prescription_publishes_event_and_get(ctx):
    c, app, bus = ctx
    e = mk_enc(c)
    item = {"drug_id": "DRG-1", "drug_name": "Amoxicillin 500mg", "dose_mg": 500, "frequency_per_day": 3, "days": 5,
            "quantity": 15}
    r = c.post("/v1/prescriptions", json={"encounter_id": e["encounter_id"], "items": [item]},
               headers=H("doctor", doctor_id="D-17"))
    assert r.status_code == 201 and r.json()["status"] == "issued"
    rid = r.json()["prescription_id"]
    assert c.post("/v1/prescriptions", json={"encounter_id": e["encounter_id"], "items": [item]},
                  headers=H("pharmacist")).status_code == 403
    assert c.get(f"/v1/prescriptions/{rid}", headers=H("pharmacist")).json()["items"][0]["drug_name"].startswith("Amox")
    assert c.get("/v1/prescriptions", params={"patient_id": PID}, headers=H("nurse")).json()["total"] == 1
    app.state.relay.run_once()
    env = bus.receive("pharmacy-service")[0].envelope
    assert env["event_type"] == "PrescriptionIssued" and "drug_name" not in env["data"]["items"][0]


def test_summary_and_drafts(ctx):
    c, _, _ = ctx
    e = mk_enc(c)
    eid = e["encounter_id"]
    c.post(f"/v1/encounters/{eid}/diagnoses", json={"code": "J06.9", "label": "URI"}, headers=H("doctor"))
    d = c.post(f"/v1/encounters/{eid}/summary-drafts", headers=H("doctor"),
               json={"kind": "encounter_summary", "text": "draft text",
                     "statements": [{"text": "s", "source_refs": [{"type": "note", "id": "N-1"}]}]}).json()
    assert d["status"] == "draft" and d["ai_generated"] is True
    assert c.post(f"/v1/encounters/{eid}/close", headers=H("doctor")).status_code == 422  # unresolved draft
    ap = c.post(f"/v1/summary-drafts/{d['draft_id']}/approve", json={"edited_text": "final"}, headers=H("doctor"))
    assert ap.status_code == 200 and ap.json()["status"] == "approved" and ap.json()["text"] == "final"
    assert c.post(f"/v1/summary-drafts/{d['draft_id']}/approve", headers=H("doctor")).status_code == 409
    assert c.post(f"/v1/encounters/{eid}/close", json={"summary_draft_id": d["draft_id"]},
                  headers=H("doctor")).status_code == 200
    s = c.get(f"/v1/encounters/{eid}/summary", headers=H("patient", patient_id=PID)).json()
    assert s["approved_summary"] == "final" and s["diagnoses"] == [{"code": "J06.9", "label": "URI"}]
    assert c.get(f"/v1/encounters/{eid}/summary", headers=H("patient", patient_id="P-other")).status_code == 403
    assert len(c.get(f"/v1/encounters/{eid}/summary-drafts", headers=H("doctor")).json()["items"]) == 1


def _env(t, data, producer="x-service"):
    return build_envelope(t, data, producer=producer, patient_ref=None)


def _feed(app, bus, topic, et, data):
    bus.publish(topic, build_envelope(et, data, producer="p", patient_ref=None))
    return app.state.consumers[0].poll_once()


def test_consumer_checked_in_idempotent(ctx):
    c, app, bus = ctx
    d = {"appointment_id": "A-9", "patient_id": PID, "doctor_id": "D-17", "department_id": "DEP-02",
         "checked_in_at": "2026-12-18T04:52:00Z", "walk_in": False}
    env = build_envelope("PatientCheckedIn", d, producer="appointment-service", patient_ref=None)
    bus.publish("appointment-events", env)
    bus.publish("appointment-events", env)  # same event_id -> dedup at broker; redeliver with new id below
    bus.publish("appointment-events", build_envelope("PatientCheckedIn", d, producer="appointment-service"))
    app.state.consumers[0].poll_once()
    r = c.get("/v1/encounters", params={"appointment_id": "A-9"}, headers=H("doctor")).json()
    assert r["total"] == 1 and r["items"][0]["type"] == "opd" and r["items"][0]["doctor_id"] == "D-17"


def test_consumer_admission_lifecycle(ctx):
    c, app, bus = ctx
    base = {"admission_id": "ADM-1", "patient_id": PID, "bed_id": "B-1", "ward_id": "W-1", "ward_type": "general"}
    _feed(app, bus, "bed-ward-events", "PatientAdmitted",
          {**base, "admitting_doctor_id": "D-17", "admitted_at": "2026-12-19T03:10:00Z"})
    r = c.get("/v1/encounters", params={"admission_id": "ADM-1"}, headers=H("doctor")).json()
    assert r["total"] == 1 and r["items"][0]["type"] == "ipd"
    _feed(app, bus, "bed-ward-events", "AdmissionCancelled",
          {**base, "reason_code": "entered_in_error", "cancelled_at": "2026-12-19T03:40:00Z"})
    assert c.get("/v1/encounters", params={"admission_id": "ADM-1"}, headers=H("doctor")).json()["items"][0]["status"] == "cancelled"
    # late PatientAdmitted for a cancelled admission is ignored; discharge of unknown admission records a link
    _feed(app, bus, "bed-ward-events", "PatientAdmitted",
          {**base, "admitting_doctor_id": "D-17", "admitted_at": "2026-12-19T03:11:00Z"})
    assert c.get("/v1/encounters", params={"admission_id": "ADM-1"}, headers=H("doctor")).json()["total"] == 1
    _feed(app, bus, "bed-ward-events", "PatientDischarged",
          {**base, "admission_id": "ADM-2", "admitted_at": "2026-12-19T03:10:00Z",
           "discharged_at": "2026-12-21T09:00:00Z", "stays": []})
    with app.state.session_factory() as s:
        assert s.get(m.AdmissionLink, "ADM-2").status == "discharged"


def test_consumer_result_copy_and_dispensed(ctx, monkeypatch):
    c, app, bus = ctx
    e = mk_enc(c)
    o = c.post(f"/v1/encounters/{e['encounter_id']}/orders", json={"tests": ["K"]},
               headers=H("doctor", doctor_id="D-17")).json()
    rx = c.post("/v1/prescriptions", headers=H("doctor"), json={"encounter_id": e["encounter_id"], "items": [
        {"drug_id": "DRG-1", "drug_name": "X", "dose_mg": 5, "frequency_per_day": 1, "days": 1, "quantity": 1}]}).json()
    monkeypatch.setattr(consumers, "fetch_lab_results", lambda oid: {
        "resulted_at": "2026-12-18T07:10:03Z",
        "results": [{"test_code": "K", "value": 6.8, "unit": "mmol/L", "ref_low": 3.5, "ref_high": 5.1,
                     "flag": "critical_high"}]})
    _feed(app, bus, "lab-events", "LabResultReady", {
        "result_ref": "RS-1", "order_id": o["order_id"], "encounter_id": e["encounter_id"], "patient_id": PID,
        "doctor_id": "D-17", "tests": ["K"], "abnormal": True, "abnormal_tests": ["K"], "critical": True,
        "entered_at": "2026-12-18T07:10:03Z"})
    res = c.get("/v1/results", params={"order_id": o["order_id"]}, headers=H("doctor")).json()
    assert res["total"] == 1 and res["items"][0]["results"][0]["flag"] == "critical_high"
    assert c.get("/v1/orders", params={"encounter_id": e["encounter_id"]}, headers=H("doctor")).json()["items"][0]["status"] == "resulted"
    assert c.get("/v1/results", headers=H("doctor")).status_code == 400
    _feed(app, bus, "pharmacy-events", "MedicationDispensed", {
        "dispense_id": "DS-1", "prescription_id": rx["prescription_id"], "encounter_id": e["encounter_id"],
        "patient_id": PID, "items": [{"drug_id": "DRG-1", "quantity": 1}], "complete": True})
    assert c.get(f"/v1/prescriptions/{rx['prescription_id']}", headers=H("doctor")).json()["status"] == "dispensed"


def test_service_token_scope_and_sre_denied(ctx):
    c, _, _ = ctx
    e = mk_enc(c)
    ok = c.get(f"/v1/encounters/{e['encounter_id']}", headers=H("service", scope="emr:read"))
    assert ok.status_code == 200
    assert c.get(f"/v1/encounters/{e['encounter_id']}", headers=H("service", scope="other")).status_code == 403
    assert c.get(f"/v1/encounters/{e['encounter_id']}", headers=H("sre")).status_code == 403
    assert c.get(f"/v1/encounters/{e['encounter_id']}").json()["error"]["code"] == "AUTH_INVALID"


def test_seed_idempotent():
    from common.db import create_all, make_session_factory
    from services.emr.app.seed import seed
    eng = make_engine(url="sqlite://")
    create_all(eng)
    sf = make_session_factory(eng)
    a, b = seed(sf), seed(sf)
    assert a == b
