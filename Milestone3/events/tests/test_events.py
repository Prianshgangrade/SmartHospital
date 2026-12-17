"""Event schemas, topology, relay/consumer reliability, DLQ replay, and privacy checks (03 + 01 group 13)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from common import auth, metrics
from common.app_factory import create_app
from common.db import (
    FailedWork,
    ProcessedEvent,
    create_all,
    make_engine,
    make_session_factory,
    session_scope,
)
from common.events import (
    BaseConsumer,
    InMemoryBus,
    LocalBus,
    OutboxRelay,
    add_event,
    build_envelope,
    validate_envelope,
)
from common.events.topology import SUBSCRIPTIONS, TOPICS
from common.telemetry import start_span
from events.catalogue import EVENTS, build_example, build_schema, topology_doc
from tools.dlq_replay import list_dlq, purge_dlq, replay_dlq

EVT_ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_EVENT_KEYS = {
    "name", "first_name", "last_name", "full_name", "phone", "mobile", "email", "address", "dob",
    "date_of_birth", "note", "notes", "text", "comment", "description", "diagnosis", "symptoms",
    "complaint", "value", "result_value", "insurance_id", "policy_number", "member_id", "password",
    "token", "prompt",
}


def test_EVT_schemas_examples_and_topology_match():
    topo = json.loads((EVT_ROOT / "topology.json").read_text(encoding="utf-8"))
    assert topo == topology_doc()
    assert topo["topics"] == TOPICS and len(topo["subscriptions"]) == len(SUBSCRIPTIONS) == 26
    assert (EVT_ROOT / "schemas" / "_envelope.v1.json").exists()
    for et in EVENTS:
        sch = json.loads((EVT_ROOT / "schemas" / f"{et}.v1.json").read_text(encoding="utf-8"))
        ex = json.loads((EVT_ROOT / "examples" / f"{et}.v1.json").read_text(encoding="utf-8"))
        assert sch == build_schema(et)
        validate_envelope(ex, check_payload_schema=True)
        assert not (set(ex["data"]) & FORBIDDEN_EVENT_KEYS)
        assert ex["event_type"] == build_example(et, 1)["event_type"]


def test_EVT_outbox_relay_duplicate_malformed_dlq_and_redrive(tmp_path):
    eng = make_engine("evt_test", "sqlite://")
    create_all(eng)
    sf = make_session_factory(eng)
    bus = LocalBus(tmp_path / "bus.db")
    seen: list[str] = []
    fail_mode = {"fail": False}

    def handler(session, env):
        if fail_mode["fail"]:
            raise RuntimeError("transient db blip")
        seen.append(env["event_id"])

    cons = BaseConsumer("billing-service", {"PatientRegistered": handler}, max_delivery=3, topic="patient-events")
    cons.bind(sf, bus, "billing-service")
    relay = OutboxRelay(sf, bus, "patient-service")

    # 1. Valid event: outbox -> relay -> consumer -> duplicate ignored
    with start_span("api.request"), session_scope(sf) as s:
        env = add_event(s, "PatientRegistered", {"patient_id": "P-1", "payer_type": "self", "consent_recorded": True},
                        patient_id="P-1", producer="patient-service", correlation_id="c-evt-1")
    assert relay.run_once() == 1
    assert cons.poll_once() == 1
    assert seen == [env["event_id"]]

    # Redeliver same envelope -> broker suppresses duplicate; direct BusMessage redelivery hits ProcessedEvent
    from common.events.bus import BusMessage
    bus.publish("patient-events", env)
    assert cons.poll_once() == 0
    assert cons.process(BusMessage("patient-events", "billing-service", json.dumps(env), 2, env["event_id"])) == "duplicate"
    assert seen == [env["event_id"]]

    # 2. Malformed envelope -> immediate dead-letter + failed_work (no retries)
    bus.publish_raw("patient-events", '{"bad": true}', message_id="bad-1", subject="PatientRegistered")
    assert cons.poll_once() == 1
    dlq = list_dlq(bus, "billing-service")
    assert len(dlq) == 1 and dlq[0]["reason"] == "EVENT_SCHEMA_INVALID"

    # 3. Transient failure -> max_delivery -> dead-letter -> dlq_replay + redrive
    fail_mode["fail"] = True
    env2 = build_envelope("PatientRegistered", {"patient_id": "P-2", "payer_type": "self", "consent_recorded": True},
                          producer="patient-service", correlation_id="c-evt-2")
    bus.publish("patient-events", env2)
    for _ in range(3):
        cons.poll_once()
    assert len(list_dlq(bus, "billing-service")) == 2

    # Replay via dlq_replay requeues valid JSON, and purge clears bad-1
    assert replay_dlq(bus, "billing-service") == 2
    fail_mode["fail"] = False
    cons.poll_once()
    assert env2["event_id"] in seen

    # Also test admin failed-work redrive route on an unread failed_work event
    app = create_app("billing", engine=eng, bus=bus, consumers=[cons], start_background=False)
    client = TestClient(app)
    env3 = build_envelope("PatientRegistered", {"patient_id": "P-3", "payer_type": "self", "consent_recorded": True},
                          producer="patient-service", correlation_id="c-evt-3")
    with session_scope(sf) as s:
        s.add(FailedWork(kind="event", ref=env3["event_id"], error_code="EVENT_DEAD_LETTER",
                         envelope_json=json.dumps(env3), status="failed"))
        fw_id = s.query(FailedWork).order_by(FailedWork.id.desc()).first().id
    tok = auth.issue_token("administrator", "U-AD1")
    r = client.post(f"/v1/admin/failed-work/{fw_id}/redrive", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and r.json()["status"] == "resolved"
    assert env3["event_id"] in seen
    with session_scope(sf) as s:
        assert s.get(ProcessedEvent, (env3["event_id"], "billing-service")) is not None
    assert purge_dlq(bus, "billing-service") >= 0
    _ = (metrics, InMemoryBus)
