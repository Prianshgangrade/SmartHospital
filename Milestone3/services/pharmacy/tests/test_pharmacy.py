import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from common.db import Outbox
from common.events import build_envelope
from common.testing import auth_headers, make_test_app
from services.pharmacy.app import logic
from services.pharmacy.app.api import router
from services.pharmacy.app.consumers import make_consumer
from services.pharmacy.app.seed import seed

PH = lambda: auth_headers("pharmacist")  # noqa: E731


@pytest.fixture
def ctx():
    cons = make_consumer()
    app = make_test_app("pharmacy-service", [router], [cons])
    seed(app.state.session_factory)
    return TestClient(app), app, cons


def events(app):
    with app.state.session_factory() as s:
        return [(o.event_type, json.loads(o.payload_json)) for o in s.scalars(select(Outbox).order_by(Outbox.id))]


def issue(app, cons, rx_id="RX-T1", items=None, allergy=None):
    items = items or [{"drug_id": "DRG-PARACETAMOL", "dose_mg": 500, "frequency_per_day": 3, "days": 5, "quantity": 15}]
    env = build_envelope("PrescriptionIssued", {"prescription_id": rx_id, "encounter_id": "E-1", "patient_id": "P-1",
                                                "doctor_id": "D-1", "items": items,
                                                **({"allergy_classes": allergy} if allergy else {})},
                         producer="emr-service", patient_ref="p_0123456789ab")
    app.state.bus.publish("emr-events", env)
    cons.poll_once()
    return env


def test_consume_creates_queue_entry_idempotently(ctx):
    c, app, cons = ctx
    env = issue(app, cons)
    app.state.bus.publish("emr-events", env)  # duplicate delivery
    cons.poll_once()
    r = c.get("/v1/pharmacy/queue", headers=PH())
    assert r.status_code == 200 and r.json()["total"] == 4  # 3 fixtures + 1
    rx = c.get("/v1/pharmacy/prescriptions/RX-T1", headers=PH()).json()
    assert rx["status"] == "pending_verification" and rx["items"][0]["drug_name"] == "Paracetamol 500mg"
    assert rx["verification"] is None


def test_allergy_warning_blocks_approve(ctx):
    c, app, cons = ctx
    issue(app, cons, "RX-A", [{"drug_id": "DRG-AMOXICILLIN", "dose_mg": 500, "frequency_per_day": 3, "days": 5,
                               "quantity": 15}], allergy=["PENICILLIN"])
    r = c.post("/v1/pharmacy/queue/RX-A/verify", json={"decision": "approve"}, headers=PH())
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"
    r = c.post("/v1/pharmacy/queue/RX-A/verify", json={"decision": "override", "reason": "benefit outweighs risk, monitored",
                                                       "warning_refs": ["W1"]}, headers=PH())
    assert r.status_code == 200 and r.json()["status"] == "verified"
    assert r.json()["verification"]["decision"] == "override"


def test_verify_rules(ctx):
    c, app, cons = ctx
    h = PH()
    assert c.post("/v1/pharmacy/queue/RX-FIXTURE01/verify", json={"decision": "reject"}, headers=h).status_code == 422
    assert c.post("/v1/pharmacy/queue/RX-FIXTURE01/verify", json={"decision": "reject", "reason": "too short"},
                  headers=h).status_code == 422  # < 10 chars
    r = c.post("/v1/pharmacy/queue/RX-FIXTURE01/verify", json={"decision": "approve"}, headers=h)
    assert r.json()["status"] == "verified"
    r = c.post("/v1/pharmacy/queue/RX-FIXTURE01/verify", json={"decision": "approve"}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "INVALID_STATE"
    assert c.post("/v1/pharmacy/queue/NOPE/verify", json={"decision": "approve"}, headers=h).status_code == 404
    r = c.post("/v1/pharmacy/queue/RX-FIXTURE02/verify", json={"decision": "approve"}, headers=auth_headers("doctor"))
    assert r.status_code == 403
    r = c.post("/v1/pharmacy/queue/RX-FIXTURE02/verify", json={"decision": "approve", "x": 1}, headers=h)
    assert r.status_code == 400


def test_dispense_reduces_stock_and_low_stock_alert(ctx):
    """Acceptance: stock reduced on dispense; StockBelowReorderLevel at the reorder level."""
    c, app, cons = ctx
    h = PH()
    before = c.get("/v1/stock/DRG-OMEPRAZOLE", headers=h).json()
    assert before["on_hand"] == 21 and before["reorder_level"] == 20 and not before["below_reorder"]
    # not verified yet -> 409
    r = c.post("/v1/dispense", json={"prescription_id": "RX-FIXTURE03"}, headers={**h, "Idempotency-Key": "k0"})
    assert r.status_code == 409
    assert c.post("/v1/pharmacy/queue/RX-FIXTURE03/verify", json={"decision": "approve"}, headers=h).status_code == 200
    # idempotency key required
    assert c.post("/v1/dispense", json={"prescription_id": "RX-FIXTURE03"}, headers=h).status_code == 400
    r = c.post("/v1/dispense", json={"prescription_id": "RX-FIXTURE03"}, headers={**h, "Idempotency-Key": "k1"})
    assert r.status_code == 201
    d = r.json()
    assert d["items"] == [{"drug_id": "DRG-OMEPRAZOLE", "quantity": 1}]
    after = c.get("/v1/stock/DRG-OMEPRAZOLE", headers=h).json()
    assert after["on_hand"] == 20 and after["below_reorder"] is True
    evs = events(app)
    types = [t for t, _ in evs]
    assert "MedicationDispensed" in types and types.count("StockBelowReorderLevel") == 1
    low = dict(evs)["StockBelowReorderLevel"]
    assert low["data"]["current_stock"] == 20 and low["data"]["reorder_level"] == 20 and low["patient_ref"] is None
    assert dict(evs)["MedicationDispensed"]["data"]["dispense_id"] == d["dispense_id"]
    # replay is idempotent: no second dispense
    r2 = c.post("/v1/dispense", json={"prescription_id": "RX-FIXTURE03"}, headers={**h, "Idempotency-Key": "k1"})
    assert r2.json() == d and r2.headers["Idempotent-Replay"] == "true"
    assert c.get("/v1/stock/DRG-OMEPRAZOLE", headers=h).json()["on_hand"] == 20
    assert c.get(f"/v1/dispense/{d['dispense_id']}", headers=h).json()["prescription_id"] == "RX-FIXTURE03"
    alerts = c.get("/v1/stock?below_reorder=true", headers=h).json()
    assert "DRG-OMEPRAZOLE" in [i["drug_id"] for i in alerts["items"]]


def test_insufficient_stock_dispenses_nothing(ctx):
    c, app, cons = ctx
    h = PH()
    issue(app, cons, "RX-OUT", [{"drug_id": "DRG-SALBUTAMOL", "dose_mg": 0.1, "frequency_per_day": 2, "days": 5,
                                 "quantity": 1},
                                {"drug_id": "DRG-PARACETAMOL", "dose_mg": 500, "frequency_per_day": 3, "days": 5,
                                 "quantity": 10}])
    rx = c.get("/v1/pharmacy/prescriptions/RX-OUT", headers=h).json()
    assert rx["items"][0]["on_hand"] == 0
    assert c.post("/v1/pharmacy/queue/RX-OUT/verify", json={"decision": "approve"}, headers=h).status_code == 200
    r = c.post("/v1/dispense", json={"prescription_id": "RX-OUT"}, headers={**h, "Idempotency-Key": "k2"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INSUFFICIENT_STOCK"
    assert c.get("/v1/stock/DRG-PARACETAMOL", headers=h).json()["on_hand"] == 500
    assert not [t for t, _ in events(app) if t == "MedicationDispensed"]


def test_stock_endpoints(ctx):
    c, app, cons = ctx
    h = PH()
    r = c.get("/v1/stock/DRG-OMEPRAZOLE?quantity=50", headers=h).json()
    assert r["requested"] == 50 and r["sufficient"] is False
    r = c.post("/v1/stock/DRG-OMEPRAZOLE/receive", json={"quantity": 10, "batch_ref": "B1"}, headers=h)
    assert r.json()["on_hand"] == 31
    r = c.put("/v1/stock/DRG-OMEPRAZOLE/reorder-level", json={"reorder_level": 40}, headers=h)
    assert r.json()["reorder_level"] == 40 and r.json()["below_reorder"] is True
    assert c.get("/v1/stock/NOPE", headers=h).status_code == 404
    assert c.get("/v1/stock", headers=auth_headers("patient", "P-1")).status_code == 403
    sv = auth_headers("service", scope="ops:read")
    assert c.get("/v1/stock?below_reorder=true", headers=sv).status_code == 200


def test_drugs_catalog(ctx):
    c, *_ = ctx
    h = auth_headers("doctor")
    r = c.get("/v1/drugs?q=warfarin", headers=h).json()
    assert r["total"] == 1 and r["items"][0]["drug_id"] == "DRG-WARFARIN"
    assert c.get("/v1/drugs/DRG-WARFARIN", headers=h).json()["drug_class"] == "cardiovascular"
    assert c.get("/v1/drugs/NOPE", headers=h).status_code == 404
    assert c.get("/v1/drugs", headers=auth_headers("billing_officer")).status_code == 403


def test_logic_warnings_sorted_and_reorder_edge():
    drugs = {"A": {"allergy_classes": [], "dose_min_mg": 10, "dose_max_mg": 100, "max_daily_mg": 200,
                   "dose_source_id": "kb-di-008"}}
    w = logic.compute_warnings([{"drug_id": "A", "dose_mg": 150, "frequency_per_day": 3, "quantity": 5}], drugs, [],
                               {"A": 100})
    assert w[0]["code"] == "DOSE_HIGH" and w[0]["severity"] == "MAJOR"  # 450 > 1.5*200
    assert logic.crossed_reorder(21, 20, 20) and not logic.crossed_reorder(20, 19, 20)
