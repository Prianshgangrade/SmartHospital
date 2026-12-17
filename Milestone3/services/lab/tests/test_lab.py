import json
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from common.db import make_engine, utcnow
from common.events.bus import InMemoryBus
from common.events.envelope import build_envelope
from common.testing import auth_headers
from services.lab.app import models as m
from services.lab.app.consumers import mark_overdue
from services.lab.app.logic import flag
from services.lab.app.main import build_app
from services.lab.app.seed import seed

PID = "P-1001"


@pytest.fixture
def ctx():
    bus = InMemoryBus()
    app = build_app(engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    seed(app.state.session_factory)
    return TestClient(app), app, bus


def H(role, **kw):
    return auth_headers(role, **kw)


def IK():
    return {"Idempotency-Key": str(uuid.uuid4())}


def order(app, bus, tests=("K",), priority="routine", doctor="D-17", oid=None):
    d = {"order_id": oid or f"LO-{uuid.uuid4().hex[:6]}", "encounter_id": "E-1", "patient_id": PID,
         "doctor_id": doctor, "tests": list(tests), "priority": priority}
    bus.publish("emr-events", build_envelope("LabOrdered", d, producer="emr-service"))
    app.state.consumers[0].poll_once()
    return d["order_id"]


def collect(c, oid):
    r = c.post(f"/v1/lab/orders/{oid}/sample", json={"sample_type": "blood"}, headers=H("lab_technician"))
    assert r.status_code == 200, r.text
    return r.json()


def test_flag_rule_boundaries():
    k = (3.5, 5.1, 2.5, 6.5)
    assert flag(6.5, *k) == "critical_high" and flag(6.4, *k) == "high" and flag(5.1, *k) == "normal"
    assert flag(3.4, *k) == "low" and flag(2.5, *k) == "critical_low"
    assert flag(1000, 7, 56, None, 1000) == "critical_high" and flag(201, 0, 200, None, None) == "high"
    assert flag(12.0, 12.0, 17.0, 7.0, 20.0) == "normal" and flag(10.5, 12.0, 17.0, 7.0, 20.0) == "low"


def test_consumer_creates_order_idempotently_and_list_priority(ctx):
    c, app, bus = ctx
    a = order(app, bus, priority="routine", oid="LO-A")
    d = {"order_id": "LO-A", "encounter_id": "E-1", "patient_id": PID, "doctor_id": "D-17", "tests": ["K"],
         "priority": "routine"}
    bus.publish("emr-events", build_envelope("LabOrdered", d, producer="emr-service"))
    app.state.consumers[0].poll_once()
    b = order(app, bus, priority="stat", oid="LO-B")
    r = c.get("/v1/lab/orders", headers=H("lab_technician")).json()
    assert r["total"] == 2 and [x["order_id"] for x in r["items"]] == [b, a]
    assert r["items"][0]["status"] == "ordered"
    assert c.get("/v1/lab/orders", params={"priority": "stat"}, headers=H("doctor")).json()["total"] == 1
    assert c.get("/v1/lab/orders", headers=H("pharmacist")).status_code == 403
    assert c.get("/v1/lab/orders/LO-B", headers=H("nurse")).json()["order_id"] == "LO-B"
    assert c.get("/v1/lab/orders/LO-nope", headers=H("nurse")).status_code == 404


def test_sample_state_machine(ctx):
    c, app, bus = ctx
    oid = order(app, bus)
    r = collect(c, oid)
    assert r["status"] == "sample_collected" and r["sample_id"].startswith("SMP-")
    assert c.post(f"/v1/lab/orders/{oid}/sample", json={"sample_type": "blood"},
                  headers=H("lab_technician")).json()["error"]["code"] == "INVALID_STATE"
    assert c.post(f"/v1/lab/orders/{oid}/sample", json={"sample_type": "x"},
                  headers=H("lab_technician")).status_code == 400


def test_results_validation_state_and_idempotency(ctx):
    c, app, bus = ctx
    oid = order(app, bus, tests=("HGB", "WBC"))
    body = {"results": [{"test_code": "HGB", "value": 10.5}, {"test_code": "WBC", "value": 7.0}]}
    h = {**H("lab_technician"), **IK()}
    assert c.post(f"/v1/lab/orders/{oid}/results", json=body, headers=H("lab_technician")).status_code == 400  # no key
    assert c.post(f"/v1/lab/orders/{oid}/results", json=body, headers=h).json()["error"]["code"] == "INVALID_STATE"
    collect(c, oid)
    bad = c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "HGB", "value": 1}]}, headers=h)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "RULE_VIOLATION"
    assert c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "HGB", "value": -1},
                  {"test_code": "WBC", "value": 1}]}, headers=h).status_code == 400
    r = c.post(f"/v1/lab/orders/{oid}/results", json=body, headers=h)
    assert r.status_code == 201
    j = r.json()
    assert [x["flag"] for x in j["results"]] == ["low", "normal"] and j["critical_alert_ids"] == []
    assert j["results"][0]["unit"] == "g/dL" and j["results"][0]["abnormal"] is True
    rep = c.post(f"/v1/lab/orders/{oid}/results", json=body, headers=h)
    assert rep.status_code == 201 and rep.headers["Idempotent-Replay"] == "true" and rep.json() == j
    other = c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "HGB", "value": 14},
                   {"test_code": "WBC", "value": 7}]}, headers=h)
    assert other.status_code == 422 and other.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    again = c.post(f"/v1/lab/orders/{oid}/results", json=body, headers={**H("lab_technician"), **IK()})
    assert again.status_code == 409
    assert c.post(f"/v1/lab/orders/{oid}/results", json=body, headers={**H("nurse"), **IK()}).status_code == 403
    g = c.get(f"/v1/lab/orders/{oid}/results", headers=H("doctor")).json()
    assert g["status"] == "resulted" and g["turnaround_ms"] >= 0 and g["explanation_text"] is None


def test_noncritical_publishes_result_ready_only(ctx):
    c, app, bus = ctx
    oid = order(app, bus, tests=("HGB",))
    collect(c, oid)
    c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "HGB", "value": 14.0}]},
           headers={**H("lab_technician"), **IK()})
    app.state.relay.run_once()
    types = [x.envelope["event_type"] for x in bus.receive("notification-service", 20)]
    assert types == ["LabResultReady"]
    env = bus.receive("emr-service", 5)[0].envelope
    assert env["data"]["abnormal"] is False and env["data"]["critical"] is False and "value" not in json.dumps(env)


def test_critical_value_alert_event_within_one_minute_T4(ctx):
    c, app, bus = ctx
    oid = order(app, bus, tests=("K",))
    collect(c, oid)
    t0 = utcnow()
    r = c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "K", "value": 6.8}]},
               headers={**H("lab_technician"), **IK()})
    assert r.status_code == 201
    j = r.json()
    assert j["results"][0]["flag"] == "critical_high" and len(j["critical_alert_ids"]) == 1
    app.state.relay.run_once()
    t_pub = utcnow()
    msgs = [x.envelope for x in bus.receive("notification-service", 20)]
    types = sorted(e["event_type"] for e in msgs)
    assert types == ["CriticalLabValueDetected", "LabResultReady"]
    crit = next(e for e in msgs if e["event_type"] == "CriticalLabValueDetected")
    assert crit["data"]["direction"] == "high" and crit["data"]["alert_id"] == j["critical_alert_ids"][0]
    assert crit["data"]["doctor_id"] == "D-17" and "value" not in crit["data"]
    with app.state.session_factory() as s:
        a = s.get(m.CriticalAlert, j["critical_alert_ids"][0])
        assert a.status == "sent" and a.flag == "critical_high"
        assert timedelta(0) <= a.detected_at - t0 < timedelta(seconds=60)
        assert t_pub - a.detected_at < timedelta(seconds=60)


def test_critical_ack_idempotent_and_listing(ctx):
    c, app, bus = ctx
    oid = order(app, bus, tests=("K",))
    collect(c, oid)
    aid = c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "K", "value": 2.0}]},
                 headers={**H("lab_technician"), **IK()}).json()["critical_alert_ids"][0]
    mine = c.get("/v1/lab/critical-alerts", headers=H("doctor", doctor_id="D-17")).json()
    other = c.get("/v1/lab/critical-alerts", headers=H("doctor", doctor_id="D-99")).json()
    assert mine["total"] == 1 and mine["items"][0]["flag"] == "critical_low" and other["total"] == 0
    assert c.post(f"/v1/lab/critical-alerts/{aid}/ack", headers=H("lab_technician")).status_code == 403
    a = c.post(f"/v1/lab/critical-alerts/{aid}/ack", headers=H("doctor", doctor_id="D-17")).json()
    assert a["status"] == "acknowledged" and a["acknowledged_by_role"] == "doctor" and a["ack_seconds"] >= 0
    again = c.post(f"/v1/lab/critical-alerts/{aid}/ack", headers=H("doctor")).json()
    assert again["acknowledged_at"] == a["acknowledged_at"]
    assert c.post("/v1/lab/critical-alerts/CA-nope/ack", headers=H("doctor")).status_code == 404
    assert c.get("/v1/lab/critical-alerts", params={"status": "acknowledged"}, headers=H("administrator")).json()["total"] == 1


def test_overdue_scheduler_marks_late_once_and_ack_still_allowed(ctx):
    c, app, bus = ctx
    oid = order(app, bus, tests=("K",))
    collect(c, oid)
    aid = c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "K", "value": 7.0}]},
                 headers={**H("lab_technician"), **IK()}).json()["critical_alert_ids"][0]
    assert mark_overdue(app.state.session_factory) == 0
    later = utcnow() + timedelta(minutes=11)
    assert mark_overdue(app.state.session_factory, later) == 1
    assert mark_overdue(app.state.session_factory, later) == 0
    app.state.relay.run_once()
    types = [x.envelope["event_type"] for x in bus.receive("notification-service", 20)]
    assert types.count("CriticalLabValueOverdue") == 1
    assert c.get("/v1/lab/critical-alerts", params={"status": "late"}, headers=H("doctor", doctor_id="D-17")).json()["total"] == 1
    assert c.post(f"/v1/lab/critical-alerts/{aid}/ack", headers=H("doctor")).json()["status"] == "acknowledged"


def test_explanation_draft_and_release_to_patient(ctx):
    c, app, bus = ctx
    oid = order(app, bus, tests=("GLU",))
    d = c.post(f"/v1/lab/orders/{oid}/explanation-draft", json={"text": "t", "sources": []}, headers=H("doctor"))
    assert d.status_code == 409  # not resulted
    collect(c, oid)
    c.post(f"/v1/lab/orders/{oid}/results", json={"results": [{"test_code": "GLU", "value": 120}]},
           headers={**H("lab_technician"), **IK()})
    pat = H("patient", patient_id=PID)
    assert c.get(f"/v1/lab/orders/{oid}", headers=pat).status_code == 403  # not released
    assert c.get(f"/v1/lab/orders/{oid}/results", headers=pat).status_code == 403
    assert c.post(f"/v1/lab/orders/{oid}/release", headers=H("doctor")).status_code == 422  # no text/draft
    d = c.post(f"/v1/lab/orders/{oid}/explanation-draft",
               json={"text": "Your sugar is a bit high.", "sources": [{"title": "KB", "url": "https://x.example"}]},
               headers=H("doctor"))
    assert d.status_code == 201 and d.json()["status"] == "draft" and d.json()["ai_generated"] is True
    assert c.get(f"/v1/lab/orders/{oid}/results", headers=pat).status_code == 403  # draft invisible
    rel = c.post(f"/v1/lab/orders/{oid}/release", headers=H("doctor"))
    assert rel.status_code == 200 and rel.json()["released_to_patient"] is True
    assert rel.json()["explanation_text"] == "Your sugar is a bit high."
    assert c.post(f"/v1/lab/orders/{oid}/release", headers=H("doctor")).status_code == 409
    got = c.get(f"/v1/lab/orders/{oid}/results", headers=pat)
    assert got.status_code == 200 and got.json()["results"][0]["flag"] == "high"
    assert c.get(f"/v1/lab/orders/{oid}/results", headers=H("patient", patient_id="P-2")).status_code == 403
    svc = c.get(f"/v1/lab/orders/{oid}/results", headers=H("service", scope="lab:results:read"))
    assert svc.status_code == 200
    assert c.get(f"/v1/lab/orders/{oid}/results", headers=H("service", scope="x")).status_code == 403


def test_reference_ranges(ctx):
    c, _, _ = ctx
    r = c.get("/v1/lab/reference-ranges", params={"page_size": 100}, headers=H("doctor")).json()
    assert r["total"] == 40
    assert c.get("/v1/lab/reference-ranges", params={"q": "potass"}, headers=H("nurse")).json()["total"] == 1
    k = c.get("/v1/lab/reference-ranges/K", headers=H("service", scope="lab:ref:read")).json()
    assert (k["ref_low"], k["critical_high"], k["unit"]) == (3.5, 6.5, "mmol/L")
    assert c.get("/v1/lab/reference-ranges/NOPE", headers=H("doctor")).status_code == 404
    ok = c.put("/v1/lab/reference-ranges/K", json={"critical_high": 7.0}, headers=H("lab_technician"))
    assert ok.status_code == 200 and ok.json()["critical_high"] == 7.0 and ok.json()["ref_high"] == 5.1
    bad = c.put("/v1/lab/reference-ranges/K", json={"ref_high": 9.0}, headers=H("lab_technician"))
    assert bad.status_code == 422
    assert c.put("/v1/lab/reference-ranges/K", json={"ref_low": 3.0}, headers=H("doctor")).status_code == 403


def test_seed_idempotent(ctx):
    _, app, _ = ctx
    assert seed(app.state.session_factory) == seed(app.state.session_factory)
    with app.state.session_factory() as s:
        assert len(s.scalars(select(m.ReferenceRangeRow)).all()) == 40
