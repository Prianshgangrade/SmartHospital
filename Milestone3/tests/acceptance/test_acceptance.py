"""Acceptance tests TST-001..TST-010 and core end-to-end flows SCN-001..005 (05 section 8).

Local unit/contract runs exercise the real FastAPI services + OutboxRelay + InMemoryBus + Orchestrator.
Tests needing the deployed Azure gateway or live Azure resources are marked @pytest.mark.e2e / @pytest.mark.azure.
"""
from __future__ import annotations

import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from common import metrics
from common.app_factory import create_app
from common.db import AuditLog, FailedWork, Outbox, make_engine, session_scope, utcnow
from common.events import BaseConsumer, InMemoryBus, OutboxRelay, build_envelope
from common.pseudonym import patient_ref
from common.testing import auth_headers
from services.appointment.app import clients as appt_clients
from services.appointment.app.api import router as appt_router
from services.appointment.app.models import Appointment, SlotClaim
from services.bed_ward.app.api import router as bed_router
from services.bed_ward.app.seed import seed as seed_beds
from services.billing.app import clients as billing_clients
from services.billing.app.api import router as billing_router
from services.billing.app.consumers import make_consumer as make_billing_consumer
from services.billing.app.models import ClaimDocument
from services.billing.app.seed import seed as seed_billing
from services.emr.app.api import router as emr_router
from services.emr.app.models import Encounter
from services.lab.app.api import router as lab_router
from services.lab.app.consumers import make_consumer as make_lab_consumer
from services.lab.app.seed import seed as seed_lab
from services.notification.app import contacts as notify_contacts
from services.notification.app import service as notify_service
from services.notification.app.api import router as notify_router
from services.notification.app.consumers import make_consumer as make_notify_consumer
from services.notification.app.models import Notification, ScheduledNotification
from services.notification.app.seed import seed_templates
from services.patient.app.api import router as patient_router
from services.patient.app.models import Patient
from services.pharmacy.app.api import router as pharmacy_router
from services.pharmacy.app.consumers import make_consumer as make_pharmacy_consumer
from services.pharmacy.app.seed import seed as seed_pharmacy
from tools.telemetry_privacy_check import scan as privacy_scan


def test_TST_001_parallel_booking_no_double_booking(tmp_path, monkeypatch):
    class _FakeDocClient:
        def get_slot(self, slot_id: str):
            s = (datetime.now(UTC) + timedelta(days=1)).replace(hour=4, minute=0, second=0, microsecond=0)
            return {
                "slot_id": slot_id, "doctor_id": "D-1005", "department_id": "DEP-0002",
                "department_code": "DERM", "status": "free",
                "start": s.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "end": (s + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }

    monkeypatch.setattr(appt_clients, "get_doctor_client", lambda: _FakeDocClient())
    eng = make_engine(url=f"sqlite:///{(tmp_path / 't1.db').as_posix()}")
    app = create_app("appointment-service", [appt_router], engine=eng, bus=InMemoryBus(), start_background=False)
    client = TestClient(app)

    def book(i: int):
        h = auth_headers("receptionist")
        h["Idempotency-Key"] = f"t1-key-{i}"
        r = client.post("/v1/appointments", json={"patient_id": f"P-{2020 + i}", "slot_id": "SL-T1"}, headers=h)
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=20) as ex:
        res = list(ex.map(book, range(20)))
    statuses = [c for c, _ in res]
    assert statuses.count(201) == 1 and statuses.count(409) == 19
    with session_scope(app.state.session_factory) as s:
        assert s.scalar(select(func.count()).select_from(Appointment)) == 1
        assert s.scalar(select(func.count()).select_from(SlotClaim)) == 1
        assert s.scalar(select(func.count()).select_from(Outbox).where(Outbox.event_type == "AppointmentBooked")) == 1


def test_TST_002_patient_scope_forbidden_and_audited(caplog):
    bus = InMemoryBus()
    pt_app = create_app("patient-service", [patient_router], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    ap_app = create_app("appointment-service", [appt_router], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    em_app = create_app("emr-service", [emr_router], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)

    with session_scope(pt_app.state.session_factory) as s:
        for pid, name in (("P-01", "Patient Alpha"), ("P-02", "Patient Beta")):
            s.add(Patient(patient_id=pid, full_name=name, name_key=name.lower(), date_of_birth=date(1990, 1, 1),
                          sex="female", phone="+919000011111", dup_key=f"k-{pid}",
                          consent_data_processing=True, consent_notifications=True))
    with session_scope(em_app.state.session_factory) as s:
        s.add(Encounter(encounter_id="E-B", patient_id="P-02", doctor_id="D-1", type="opd", status="open"))

    pt_c, ap_c, em_c = TestClient(pt_app), TestClient(ap_app), TestClient(em_app)
    hdr_a = auth_headers("patient", sub="U-PA", patient_id="P-01")
    before = metrics.get_total("sh.auth.failures", reason="forbidden_scope")

    assert pt_c.get("/v1/patients/P-01", headers=hdr_a).status_code == 200
    caplog.clear()
    r1 = pt_c.get("/v1/patients/P-02", headers=hdr_a)
    r2 = ap_c.get("/v1/appointments", params={"patient_id": "P-02"}, headers=hdr_a)
    r3 = em_c.get("/v1/encounters/E-B/summary", headers=hdr_a)
    r4 = pt_c.put("/v1/patients/P-01", json={"full_name": "Should Not Change"}, headers=hdr_a)

    for r in (r1, r2, r3, r4):
        assert r.status_code == 403 and r.json()["error"]["code"] == "AUTH_FORBIDDEN"
        assert "Patient Beta" not in r.text
    assert metrics.get_total("sh.auth.failures", reason="forbidden_scope") >= before + 3
    assert any("access.denied" in rec.message for rec in caplog.records)
    with session_scope(pt_app.state.session_factory) as s:
        denials = list(s.scalars(select(AuditLog).where(AuditLog.action == "deny", AuditLog.actor_sub == "U-PA")))
        assert len(denials) >= 1 and denials[0].patient_ref == patient_ref("P-01")


def test_TST_003_delayed_reminder_delivery_idempotent(monkeypatch):
    bus = InMemoryBus()
    cons = make_notify_consumer()
    app = create_app("notification-service", [notify_router], [cons], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    seed_templates(app.state.session_factory)
    monkeypatch.setattr(notify_contacts.get_resolver(), "patient", lambda pid: {
        "patient_id": pid, "phone": "+919000011122", "email": "p1@example.org", "preferred_channel": "sms",
        "notifications_consent": True,
    })

    slot_start = utcnow() + timedelta(hours=24, minutes=30)
    env = build_envelope(
        "AppointmentBooked",
        {
            "appointment_id": "A-R3", "patient_id": "P-01", "doctor_id": "D-1", "department_id": "DEP-1",
            "slot_id": "SL-R3", "slot_start": slot_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "slot_end": (slot_start + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"), "channel": "portal",
        },
        producer="appointment-service",
        patient_ref=patient_ref("P-01"),
    )
    bus.publish("appointment-events", env)
    assert cons.poll_once() == 1

    # Advance send_at of reminder_24h past due, leave reminder_2h future
    with session_scope(app.state.session_factory) as s:
        rows = list(s.scalars(select(ScheduledNotification).where(ScheduledNotification.appointment_id == "A-R3")))
        assert {r.kind for r in rows} == {"reminder_24h", "reminder_2h"}
        r24 = next(r for r in rows if r.kind == "reminder_24h")
        r24.send_at = utcnow() - timedelta(minutes=1)

    assert notify_service.run_due(app.state.session_factory)["reminders"] >= 1
    # Redeliver same event and tick again -> no duplicate reminder notification
    from common.events.bus import BusMessage
    assert cons.process(BusMessage("appointment-events", "notification-service", json.dumps(env), 2, env["event_id"])) == "duplicate"
    notify_service.run_due(app.state.session_factory)
    with session_scope(app.state.session_factory) as s:
        sent_rem = list(s.scalars(select(Notification).where(Notification.template_code == "reminder_24h")))
        assert len(sent_rem) == 1 and sent_rem[0].status == "delivered"
        r2 = s.scalars(select(ScheduledNotification).where(ScheduledNotification.appointment_id == "A-R3",
                                                           ScheduledNotification.kind == "reminder_2h")).one()
        assert r2.status == "pending"


def test_TST_004_critical_lab_alert_end_to_end(monkeypatch):
    bus = InMemoryBus()
    lab_cons = make_lab_consumer()
    ntf_cons = make_notify_consumer()
    lab_app = create_app("lab-service", [lab_router], [lab_cons], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    ntf_app = create_app("notification-service", [notify_router], [ntf_cons], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    seed_lab(lab_app.state.session_factory)
    seed_templates(ntf_app.state.session_factory)
    monkeypatch.setattr(notify_contacts.get_resolver(), "doctor", lambda did: {"doctor_id": did, "phone": "+919000011999", "email": "d1@example.org"})

    bus.publish("emr-events", build_envelope(
        "LabOrdered",
        {"order_id": "LO-CRIT", "encounter_id": "E-1", "patient_id": "P-1013", "doctor_id": "D-1001", "tests": ["K"], "priority": "stat"},
        producer="emr-service", patient_ref=patient_ref("P-1013"),
    ))
    lab_cons.poll_once()

    lc = TestClient(lab_app)
    assert lc.post("/v1/lab/orders/LO-CRIT/sample", json={"sample_type": "blood"}, headers=auth_headers("lab_technician")).status_code == 200
    r = lc.post("/v1/lab/orders/LO-CRIT/results", json={"results": [{"test_code": "K", "value": 6.8}]},
                headers={**auth_headers("lab_technician"), "Idempotency-Key": str(uuid.uuid4())})
    assert r.status_code == 201 and r.json()["results"][0]["flag"] == "critical_high"

    with session_scope(lab_app.state.session_factory) as s:
        ev = s.scalars(select(Outbox).where(Outbox.event_type == "CriticalLabValueDetected")).one()
        assert "6.8" not in ev.payload_json

    relay = OutboxRelay(lab_app.state.session_factory, bus, "lab-service")
    assert relay.run_once() >= 1
    assert ntf_cons.poll_once() >= 1
    with session_scope(ntf_app.state.session_factory) as s:
        n = s.scalars(select(Notification).where(Notification.template_code == "critical_lab_alert")).one()
        assert n.status == "delivered" and n.recipient_ref == "D-1001"


def test_TST_005_malformed_event_dlq_and_valid_follows():
    bus = InMemoryBus()
    seen: list[str] = []
    cons = BaseConsumer("lab-service", {"LabOrdered": lambda s, e: seen.append(e["event_id"])}, topic="emr-events")
    eng = make_engine(url="sqlite://")
    app = create_app("lab-service", [lab_router], [cons], engine=eng, bus=bus, start_background=False)

    bus.publish_raw("emr-events", '{"event_type":"LabOrdered"}', message_id="bad-t5", subject="LabOrdered")
    valid = build_envelope("LabOrdered", {"order_id": "LO-OK", "encounter_id": "E-1", "patient_id": "P-1",
                                          "doctor_id": "D-1", "tests": ["HGB"], "priority": "routine"},
                           producer="emr-service", patient_ref=patient_ref("P-1"))
    bus.publish("emr-events", valid)
    assert cons.poll_once() == 2
    assert seen == [valid["event_id"]]
    assert len(bus.dead_letters("lab-service")) == 1
    with session_scope(app.state.session_factory) as s:
        fw = s.scalars(select(FailedWork)).one()
        assert fw.kind == "event" and fw.error_code == "EVENT_SCHEMA_INVALID"


def test_TST_006_pharmacy_allergy_override_workflow():
    bus = InMemoryBus()
    cons = make_pharmacy_consumer()
    app = create_app("pharmacy-service", [pharmacy_router], [cons], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    seed_pharmacy(app.state.session_factory)
    c = TestClient(app)

    env = build_envelope(
        "PrescriptionIssued",
        {
            "prescription_id": "RX-T6", "encounter_id": "E-1", "patient_id": "P-1012", "doctor_id": "D-1",
            "allergy_classes": ["PENICILLIN"],
            "items": [{"drug_id": "DRG-AMOXICILLIN", "dose_mg": 500, "frequency_per_day": 3, "days": 5, "quantity": 15}],
        },
        producer="emr-service", patient_ref=patient_ref("P-1012"),
    )
    bus.publish("emr-events", env)
    cons.poll_once()

    ph = auth_headers("pharmacist", sub="U-PH1")
    q = c.get("/v1/pharmacy/queue", headers=ph).json()
    item = next(x for x in q["items"] if x["prescription_id"] == "RX-T6")
    assert any(w["type"] == "ALLERGY" and w["severity"] == "MAJOR" for w in item["warnings"])

    assert c.post("/v1/pharmacy/queue/RX-T6/verify", json={"decision": "approve"}, headers=ph).status_code == 422
    assert c.post("/v1/pharmacy/queue/RX-T6/verify", json={"decision": "override", "reason": "short"}, headers=ph).status_code == 422
    ok = c.post("/v1/pharmacy/queue/RX-T6/verify",
                json={"decision": "override", "reason": "Clinician confirmed desensitisation protocol"}, headers=ph)
    assert ok.status_code == 200 and ok.json()["status"] == "verified" and ok.json()["verification"]["decision"] == "override"


def test_TST_007_billing_claim_precheck_gaps_and_submit(monkeypatch):
    monkeypatch.setattr(billing_clients, "get_insurance", lambda pid: {"provider": "SynthCare", "policy_number": "POL-10000015", "valid_to": "2027-12-31"})
    bus = InMemoryBus()
    cons = make_billing_consumer()
    app = create_app("billing-service", [billing_router], [cons], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    seed_billing(app.state.session_factory)
    c = TestClient(app)
    bo = auth_headers("billing_officer")

    assert c.post("/v1/charges", json={"patient_id": "P-1015", "encounter_id": "E-7", "tariff_code": "CONS-GENMED", "quantity": 1}, headers=bo).status_code == 201
    inv = c.post("/v1/invoices", json={"patient_id": "P-1015", "type": "opd", "encounter_id": "E-7"}, headers=bo).json()

    pc1 = c.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"]}, headers=bo).json()
    assert pc1["result"] == "issues_found"
    missing_docs = {f["doc_type"] for f in pc1["findings"] if f["code"] == "MISSING_DOCUMENT"}
    assert missing_docs == {"claim_form", "id_proof"}
    assert c.post("/v1/claims", json={"invoice_id": inv["invoice_id"], "precheck_id": pc1["precheck_id"]}, headers=bo).status_code == 422

    for doc_type in ("claim_form", "id_proof"):
        assert c.post("/v1/claims/documents", json={"invoice_id": inv["invoice_id"], "doc_type": doc_type, "filename": f"{doc_type}.pdf"}, headers=bo).status_code == 201
    pc2 = c.post("/v1/claims/precheck", json={"invoice_id": inv["invoice_id"]}, headers=bo).json()
    assert pc2["result"] == "ready"
    cl = c.post("/v1/claims", json={"invoice_id": inv["invoice_id"], "precheck_id": pc2["precheck_id"]}, headers=bo)
    assert cl.status_code == 201 and cl.json()["status"] == "approved"


def test_TST_009_telemetry_privacy_scan_zero_leaks(tmp_path):
    log_file = tmp_path / "run.log"
    from common import logging as shlog
    line = json.dumps({
        "ts": "2026-12-17T10:00:00Z", "level": "INFO", "service": "patient-service",
        "event": "patient.registered", "patient_ref": patient_ref("P-1021"),
        "correlation_id": "c-t9", "trace_id": "0" * 32,
    })
    kept, dropped = shlog.clean_fields({"patient_ref": patient_ref("P-1021"), "name": "Zorbin Quillfeather", "phone": "+91 90000 70001"})
    assert "name" in dropped and "phone" in dropped and "patient_ref" in kept
    log_file.write_text(line + "\n" + json.dumps(kept) + "\n", encoding="utf-8")
    assert privacy_scan([log_file]) == []


def test_SCN_004_admission_discharge_to_invoice_saga(monkeypatch):
    monkeypatch.setattr(billing_clients, "get_insurance", lambda pid: {"provider": "SynthCare", "policy_number": "POL-10000015", "valid_to": "2027-12-31"})
    bus = InMemoryBus()
    bed_app = create_app("bed-ward-service", [bed_router], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    bil_cons = make_billing_consumer()
    bil_app = create_app("billing-service", [billing_router], [bil_cons], engine=make_engine(url="sqlite://"), bus=bus, start_background=False)
    seed_beds(bed_app.state.session_factory)
    seed_billing(bil_app.state.session_factory)

    bc = TestClient(bed_app)
    nu = auth_headers("nurse")
    adm = bc.post("/v1/admissions", json={"patient_id": "P-1015", "bed_id": "B-GENA01"}, headers=nu)
    assert adm.status_code == 201
    adm_id = adm.json()["admission_id"]
    dis = bc.post(f"/v1/admissions/{adm_id}/discharge", json={}, headers=nu)
    assert dis.status_code == 200

    assert OutboxRelay(bed_app.state.session_factory, bus, "bed-ward-service").run_once() == 2
    assert bil_cons.poll_once() == 2
    bil_c = TestClient(bil_app)
    invs = bil_c.get("/v1/invoices", params={"patient_id": "P-1015"}, headers=auth_headers("billing_officer")).json()["items"]
    assert len(invs) == 1 and invs[0]["type"] == "ipd" and int(float(invs[0]["total"])) >= 1500
    _ = ClaimDocument


@pytest.mark.e2e
def test_TST_008_and_TST_010_gateway_live():
    gw = os.environ.get("GATEWAY_URL")
    if not gw:
        pytest.skip("GATEWAY_URL not set")
    for svc in ("identity", "patient", "doctor-staff", "appointment", "emr", "lab", "pharmacy", "billing", "bed-ward", "notification", "orchestrator"):
        r = httpx.get(f"{gw.rstrip('/')}/{svc}/ready", timeout=10)
        assert r.status_code in (200, 401, 403)
