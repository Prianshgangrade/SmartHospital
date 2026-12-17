import json

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select

from common import auth, metrics
from common import logging as shlog
from common.db import FailedWork, Outbox, ProcessedEvent, get_session, session_scope
from common.errors import InvalidStateError, NotFoundError
from common.events import (
    BaseConsumer,
    InMemoryBus,
    LocalBus,
    add_event,
    build_envelope,
    validate_envelope,
)
from common.pseudonym import patient_ref
from common.testing import make_test_app, mint_token

r = APIRouter()


class Body(BaseModel):
    n: int


@r.get("/v1/things/{id}")
def get_thing(id: str):
    if id == "missing":
        raise NotFoundError("no such thing")
    if id == "bad":
        raise InvalidStateError("nope")
    if id == "boom":
        raise RuntimeError("secret value 555-123-4567")
    return {"id": id}


@r.post("/v1/things")
def post_thing(b: Body):
    return {"n": b.n}


@r.get("/v1/doc-only")
def doc_only(user=Depends(auth.require_role("doctor"))):
    return {"sub": user.sub}


@r.get("/v1/patients/{pid}")
def pat(pid: str, user=Depends(auth.current_user)):
    auth.patient_scope(user, pid)
    return {"pid": pid}


@r.post("/v1/emit")
def emit(session=Depends(get_session)):
    add_event(session, "PatientRegistered", {"patient_id": "P-1"}, patient_id="P-1")
    session.commit()
    return {"ok": True}


@pytest.fixture
def client():
    app = make_test_app("test-service", [r])
    return TestClient(app, raise_server_exceptions=False), app


def test_error_body_shapes(client):
    c, _ = client
    e = c.get("/v1/things/missing").json()["error"]
    assert e["code"] == "NOT_FOUND" and e["correlation_id"].startswith("c-") and "details" not in e
    assert c.get("/v1/things/bad").status_code == 409
    v = c.post("/v1/things", json={"n": "x"})
    assert v.status_code == 400 and v.json()["error"]["code"] == "VALIDATION_ERROR"
    assert v.json()["error"]["details"][0]["field"] == "n"
    assert c.get("/nope").json()["error"]["code"] == "NOT_FOUND"
    assert c.delete("/v1/things").json()["error"]["code"] == "METHOD_NOT_ALLOWED"
    b = c.get("/v1/things/boom")
    assert b.status_code == 500 and b.json()["error"]["code"] == "INTERNAL_ERROR" and "555" not in b.text


def test_correlation_id_echo(client):
    c, _ = client
    assert c.get("/health", headers={"X-Correlation-Id": "c-abc123"}).headers["x-correlation-id"] == "c-abc123"
    assert c.get("/health").headers["x-correlation-id"].startswith("c-")
    assert c.get("/v1/things/missing", headers={"X-Correlation-Id": "c-zz"}).json()["error"]["correlation_id"] == "c-zz"
    assert c.get("/health").json() == {"status": "ok", "service": "test-service"}
    assert c.get("/ready").json()["status"] == "ready"


def test_auth_401_403_scope(client):
    c, app = client
    assert c.get("/v1/doc-only").status_code == 401
    assert c.get("/v1/doc-only", headers={"Authorization": "Bearer junk"}).json()["error"]["code"] == "AUTH_INVALID"
    h = lambda role, **k: {"Authorization": "Bearer " + mint_token(role, **k)}  # noqa: E731
    assert c.get("/v1/doc-only", headers=h("doctor")).status_code == 200
    d = c.get("/v1/doc-only", headers=h("nurse"))
    assert d.status_code == 403 and d.json()["error"]["code"] == "AUTH_FORBIDDEN"
    assert c.get("/v1/doc-only", headers={"Authorization": "Bearer " + mint_token("doctor", expires_in_s=-100)}).status_code == 401
    assert c.get("/v1/patients/P-1", headers=h("patient", patient_id="P-1")).status_code == 200
    assert c.get("/v1/patients/P-2", headers=h("patient", patient_id="P-1")).status_code == 403
    # deny was audited and counted
    assert metrics.get_total("sh.auth.failures", reason="forbidden_role") >= 1
    assert c.get("/v1/audit", headers=h("administrator")).json()["total"] >= 1
    assert c.get("/v1/audit", headers=h("sre")).status_code == 403


def test_gateway_key(monkeypatch, client):
    c, _ = client
    monkeypatch.setenv("GATEWAY_KEY", "k1")
    assert c.get("/v1/things/x").status_code == 401
    assert c.get("/health").status_code == 200
    assert c.get("/v1/things/x", headers={"X-Gateway-Key": "k1"}).status_code == 200


def test_log_drops_forbidden_fields(capsys):
    shlog.setup_logging("test-service")
    shlog.log_event("info", "x.y", name="Bob", phone="123", email="a@b.c", note="n", prompt="p", status=200)
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    for k in ("name", "phone", "email", "note", "prompt"):
        assert k not in line
    assert line["status"] == 200 and set(line["dropped_fields"]) >= {"name", "phone"}
    assert {"ts", "level", "service", "event", "trace_id", "correlation_id"} <= set(line)


def test_metric_names_exist():
    assert len(metrics.METRICS) == 28
    for n in ("sh.appointments.booked", "sh.events.dead_lettered", "sh.llm.tokens", "sh.outbox.pending", "sh.lab.critical_ack_ms"):
        assert n in metrics.METRICS
    metrics.record_booking("patient", "DEP-01")
    assert metrics.get_total(metrics.M_APPOINTMENTS_BOOKED, channel="portal") >= 1
    metrics.record_http_request("GET", 200, 42.0, service="unit-svc")
    metrics.record_db_query(12.0, service="unit-svc", ok=True)
    metrics.record_dependency_call("patient-service", 200, ok=True, duration_ms=15.0, service="unit-svc")
    metrics.record_circuit_open("patient-service", service="unit-svc")
    metrics.record_rag_query("triage", empty=False, latency_ms=9.0, service="unit-svc")
    prom = metrics.render_prometheus("unit-svc")
    for expected in (
        "sh_http_request_duration_ms_bucket",
        "sh_db_queries_total",
        "sh_dependency_requests_total",
        "sh_circuit_breaker_open_total",
        "sh_rag_queries_total",
    ):
        assert expected in prom


def test_patient_ref_vector():
    a = patient_ref("P-000001", key="test-key")
    assert a.startswith("p_") and len(a) == 14
    assert a == patient_ref("P-000001", key="test-key") != patient_ref("P-000001", key="other")
    assert patient_ref(None) is None


def _flow(bus):
    app = make_test_app("patient-service", [r], bus=bus)
    sf = app.state.session_factory
    c = TestClient(app)
    assert c.post("/v1/emit").status_code == 200
    assert app.state.relay.run_once() == 1
    assert app.state.relay.run_once() == 0
    seen = []

    def handler(session, env):
        seen.append(env["event_id"])

    cons = BaseConsumer("emr-service", {"PatientRegistered": handler}, session_factory=sf, bus=bus)
    assert cons.poll_once() == 1
    assert len(seen) == 1
    # duplicate delivery of the same event is ignored
    env = json.loads(sf().scalars(select(Outbox)).first().payload_json)
    bus.publish_raw("patient-events", json.dumps(env), env["event_id"], "PatientRegistered")
    cons.poll_once()
    assert len(seen) == 1
    with session_scope(sf) as s:
        assert s.scalars(select(ProcessedEvent)).all()
    return sf, cons


@pytest.mark.parametrize("mk", [lambda tmp: InMemoryBus(), lambda tmp: LocalBus(tmp / "bus.db")])
def test_outbox_relay_consumer_idempotent(mk, tmp_path):
    _flow(mk(tmp_path))


def test_dead_letter_malformed_and_retry(tmp_path):
    bus = LocalBus(tmp_path / "b.db")
    app = make_test_app("emr-service", [r], bus=bus)
    sf = app.state.session_factory
    cons = BaseConsumer("emr-service", {"PatientRegistered": lambda s, e: None}, session_factory=sf, bus=bus)
    bus.publish_raw("patient-events", "{not json", "m1", "PatientRegistered")
    cons.poll_once()
    assert bus.dead_letters("emr-service")[0]["reason"] == "EVENT_SCHEMA_INVALID"
    with session_scope(sf) as s:
        assert s.scalars(select(FailedWork)).first().error_code == "EVENT_SCHEMA_INVALID"

    def bad(s, e):
        raise RuntimeError("x")

    c2 = BaseConsumer("billing-service", {"PatientRegistered": bad}, session_factory=sf, bus=bus, max_delivery=3)
    env = build_envelope("PatientRegistered", {"patient_id": "P1"}, "patient-service", None)
    bus.publish("patient-events", env)
    for _ in range(4):
        c2.poll_once()
    dl = [d for d in bus.dead_letters("billing-service") if d["reason"] == "EVENT_DEAD_LETTER"]
    assert len(dl) == 1 and dl[0]["delivery_count"] == 3
    with session_scope(sf) as s:
        assert s.scalars(select(FailedWork).where(FailedWork.error_code == "EVENT_DEAD_LETTER")).first()


def test_envelope_validation():
    env = build_envelope("PatientRegistered", {"patient_id": "P1"}, "patient-service", "p_0123456789ab")
    validate_envelope(env)
    from common.errors import EventSchemaError
    with pytest.raises(EventSchemaError):
        validate_envelope({**env, "event_id": "nope"})
    with pytest.raises(EventSchemaError):
        validate_envelope({k: v for k, v in env.items() if k != "data"})
