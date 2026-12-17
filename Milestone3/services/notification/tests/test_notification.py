import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from common.db import FailedWork, utcnow
from common.events.bus import InMemoryBus
from common.events.envelope import build_envelope
from common.events.topology import topic_for
from common.testing import auth_headers, make_test_app
from services.notification.app import contacts, models  # noqa: F401
from services.notification.app.api import router
from services.notification.app.consumers import make_consumer
from services.notification.app.models import Notification, ScheduledNotification
from services.notification.app.seed import seed
from services.notification.app.service import run_due

ADMIN = lambda: auth_headers("administrator")  # noqa: E731


class FakeResolver:
    def __init__(self):
        self.patients = {"P-1": {"phone": "+919999911111", "email": "p1@example.test", "preferred_channel": "sms",
                                 "notifications_consent": True}}
        self.doctors = {"D-1": {"full_name": "Dr X", "email": "d1@example.test", "phone": "+919999922222"}}
        self.down = False

    def patient(self, pid):
        if self.down:
            from common.errors import DepUnavailableError
            raise DepUnavailableError("down")
        if pid not in self.patients:
            from common.errors import NotFoundError
            raise NotFoundError("nope")
        return self.patients[pid]

    def doctor(self, did):
        return self.doctors[did]


@pytest.fixture
def ctx():
    bus = InMemoryBus()
    cons = make_consumer()
    app = make_test_app("notification-service", [router], [cons], bus=bus)
    seed(app.state.session_factory)
    fake = FakeResolver()
    contacts.set_resolver(fake)
    c = TestClient(app)
    yield c, app, bus, cons, fake
    c.close()
    contacts.set_resolver(contacts.ContactResolver())


def publish(bus, etype, data, event_id=None, occurred_at=None, patient_id="P-1"):
    from common.pseudonym import patient_ref
    env = build_envelope(etype, data, producer="x", patient_ref=patient_ref(patient_id) if patient_id else None,
                         correlation_id="c-t1", occurred_at=occurred_at, event_id=event_id or str(uuid.uuid4()))
    bus.publish(topic_for(etype), env)
    return env


def fmt(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def booked(aid="A-1", days=3, pid="P-1"):
    slot = (utcnow() + timedelta(days=days)).replace(microsecond=0)
    return slot, {"appointment_id": aid, "patient_id": pid, "doctor_id": "D-1", "department_id": "DEP-1",
                  "slot_id": "SL-1", "slot_start": fmt(slot), "slot_end": fmt(slot + timedelta(minutes=30)),
                  "channel": "portal"}


def notifs(app, **flt):
    with app.state.session_factory() as s:
        q = select(Notification)
        for k, v in flt.items():
            q = q.where(getattr(Notification, k) == v)
        return s.scalars(q.order_by(Notification.created_at)).all()


def post(c, body, key=None, headers=None):
    h = dict(headers or ADMIN())
    if key is not False:
        h["Idempotency-Key"] = key or str(uuid.uuid4())
    return c.post("/v1/notifications", json=body, headers=h)


def test_templates_endpoints(ctx):
    c, *_ = ctx
    r = c.get("/v1/notification-templates", headers=ADMIN())
    assert r.status_code == 200 and r.json()["total"] == 17
    t = c.get("/v1/notification-templates/reminder_24h", headers=ADMIN()).json()
    assert t["placeholders"] == ["appointment_id", "date", "time"]
    assert c.get("/v1/notification-templates/nope", headers=ADMIN()).status_code == 404
    r = c.put("/v1/notification-templates/reminder_24h", json={"channel": "any", "subject": "S", "body": "Hi {{bogus}}"},
              headers=ADMIN())
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"
    r = c.put("/v1/notification-templates/reminder_24h", json={"channel": "sms", "body": "R {{appointment_id}}"},
              headers=ADMIN())
    assert r.status_code == 200 and r.json()["placeholders"] == ["appointment_id"]
    assert c.get("/v1/notification-templates", headers=auth_headers("doctor")).status_code == 403


def test_post_notification_delivered_and_idempotent(ctx):
    c, app, *_ = ctx
    body = {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready",
            "params": {"invoice_id": "INV-1"}}
    assert post(c, body, key=False).status_code == 400  # Idempotency-Key required
    r = post(c, body, key="k-1")
    assert r.status_code == 201 and r.json()["status"] == "delivered" and r.json()["channel"] == "sms"
    assert "INV-1" in r.json()["rendered_body"]
    r2 = post(c, body, key="k-1")
    assert r2.headers.get("Idempotent-Replay") == "true" and r2.json()["notification_id"] == r.json()["notification_id"]
    assert post(c, {**body, "urgency": "urgent"}, key="k-1").status_code == 422
    assert len(notifs(app)) == 1
    # doctor (non-admin) gets no rendered body
    r3 = post(c, body, key="k-2", headers=auth_headers("doctor"))
    assert r3.status_code == 201 and "rendered_body" not in r3.json()


def test_post_notification_errors(ctx):
    c, *_ = ctx
    base = {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready", "params": {}}
    r = post(c, base)
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"
    assert post(c, {**base, "template_code": "zzz"}).status_code == 404
    assert post(c, {**base, "params": {"invoice_id": "I"}, "recipient": {"type": "patient", "ref": "P-X"}}).status_code == 404
    assert post(c, base, headers=auth_headers("patient", "P-1")).status_code == 403
    sv = auth_headers("service", scope="notify:send")
    r = post(c, {**base, "params": {"invoice_id": "I"}}, headers=sv)
    assert r.status_code == 201
    assert post(c, base, headers=auth_headers("service", scope="ops:read")).status_code == 403


def test_lookup_down_returns_503(ctx):
    c, _, _, _, fake = ctx
    fake.down = True
    r = post(c, {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready",
                 "params": {"invoice_id": "I"}})
    assert r.status_code == 503 and r.json()["error"]["code"] == "DEP_UNAVAILABLE"


def test_role_recipient_mailbox_and_doctor(ctx):
    c, *_ = ctx
    r = post(c, {"recipient": {"type": "role", "ref": "pharmacist"}, "template_code": "stock_below_reorder",
                 "params": {"drug_id": "D", "current_stock": "1", "reorder_level": "5"}})
    assert r.json()["status"] == "delivered" and r.json()["channel"] == "email"
    r = post(c, {"recipient": {"type": "doctor", "ref": "D-1"}, "template_code": "lab_result_ready",
                 "params": {"order_id": "LO-1", "result_ref": "RS-1"}})
    assert r.json()["status"] == "delivered"


def test_consent_missing_skips(ctx):
    c, _, _, _, fake = ctx
    fake.patients["P-1"]["notifications_consent"] = False
    r = post(c, {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready",
                 "params": {"invoice_id": "I"}})
    assert r.json()["status"] == "cancelled" and r.json()["skip_reason"] == "no_consent" \
        and r.json()["last_error_code"] is None


def test_repeated_event_sends_once(ctx):
    c, app, bus, cons, _ = ctx
    slot, d = booked()
    env = publish(bus, "AppointmentBooked", d)
    bus.publish(topic_for("AppointmentBooked"), env)  # redelivery of the same event
    cons.poll_once(20)
    cons.poll_once(20)
    ns = notifs(app, template_code="appointment_confirmation")
    assert len(ns) == 1 and ns[0].status == "delivered"
    assert ns[0].idempotency_key == f"evt-{env['event_id']}-appointment_confirmation"
    with app.state.session_factory() as s:
        assert len(s.scalars(select(ScheduledNotification)).all()) == 2


def test_reminders_scheduled_24h_and_2h(ctx):
    c, app, bus, cons, _ = ctx
    slot, d = booked(days=3)
    publish(bus, "AppointmentBooked", d)
    cons.poll_once(20)
    r = c.get("/v1/notifications/schedule", params={"appointment_id": "A-1"}, headers=ADMIN())
    items = r.json()["items"]
    assert [i["kind"] for i in items] == ["reminder_24h", "reminder_2h"]
    assert items[0]["send_at"] == fmt(slot - timedelta(hours=24)) and items[1]["send_at"] == fmt(slot - timedelta(hours=2))
    assert all(i["status"] == "pending" for i in items)
    assert c.get("/v1/notifications/schedule", headers=ADMIN()).status_code == 400
    # nothing due yet
    assert run_due(app.state.session_factory)["reminders"] == 0
    # 24h reminder due
    run_due(app.state.session_factory, now=slot - timedelta(hours=23))
    assert len(notifs(app, template_code="reminder_24h")) == 1
    run_due(app.state.session_factory, now=slot - timedelta(hours=23))  # no double send
    assert len(notifs(app, template_code="reminder_24h")) == 1
    run_due(app.state.session_factory, now=slot - timedelta(hours=1))
    assert len(notifs(app, template_code="reminder_2h")) == 1
    items = c.get("/v1/notifications/schedule", params={"appointment_id": "A-1"}, headers=ADMIN()).json()["items"]
    assert [i["status"] for i in items] == ["sent", "sent"]


def test_reminder_rows_skipped_when_send_at_past(ctx):
    c, app, bus, cons, _ = ctx
    slot, d = booked(days=0)
    d["slot_start"] = fmt(utcnow() + timedelta(hours=5))  # 24h offset already past, 2h still future
    publish(bus, "AppointmentBooked", d)
    cons.poll_once(20)
    items = c.get("/v1/notifications/schedule", params={"appointment_id": "A-1"}, headers=ADMIN()).json()["items"]
    assert [i["kind"] for i in items] == ["reminder_2h"]


def test_failed_send_is_retried_then_failed(ctx):
    c, app, bus, cons, fake = ctx
    fake.patients["P-1"]["phone"] = "+919999990000"  # mock SMS provider fails
    r = post(c, {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready",
                 "params": {"invoice_id": "I"}})
    nid = r.json()["notification_id"]
    assert r.json()["status"] == "pending" and r.json()["attempts"] == 1
    now = utcnow()
    assert run_due(app.state.session_factory, now=now)["retries"] == 0  # not yet due
    run_due(app.state.session_factory, now=now + timedelta(seconds=61))
    run_due(app.state.session_factory, now=now + timedelta(seconds=61 + 301))
    n = c.get(f"/v1/notifications/{nid}", headers=ADMIN()).json()
    assert n["status"] == "failed" and n["attempts"] == 3 and n["last_error_code"] == "PROVIDER_FAILED"
    with app.state.session_factory() as s:
        fw = s.scalars(select(FailedWork).where(FailedWork.kind == "notification")).all()
        assert len(fw) == 1 and fw[0].ref == nid
    # manual retry once the provider recovers
    fake.patients["P-1"]["phone"] = "+919999911111"
    r = c.post(f"/v1/notifications/{nid}/retry", headers=ADMIN())
    assert r.status_code == 200 and r.json()["status"] == "delivered"
    assert c.post(f"/v1/notifications/{nid}/retry", headers=ADMIN()).json()["error"]["code"] == "INVALID_STATE"
    assert c.post("/v1/notifications/NTF-none/retry", headers=ADMIN()).status_code == 404
    with app.state.session_factory() as s:
        assert s.scalars(select(FailedWork)).one().status == "resolved"


def test_email_provider_failure_and_no_contact(ctx):
    c, _, _, _, fake = ctx
    fake.patients["P-1"].update(preferred_channel="email", email="x@fail.example")
    r = post(c, {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready",
                 "params": {"invoice_id": "I"}, "channel": "email"})
    assert r.json()["status"] == "pending"
    fake.patients["P-1"].update(phone=None, email=None)
    r = post(c, {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready",
                 "params": {"invoice_id": "I"}})
    assert r.json()["status"] == "failed" and r.json()["last_error_code"] == "NO_CONTACT"


def test_reschedule_and_cancel_replace_rows(ctx):
    c, app, bus, cons, _ = ctx
    slot, d = booked(days=3)
    publish(bus, "AppointmentBooked", d, occurred_at=fmt(utcnow() - timedelta(minutes=5)))
    cons.poll_once(20)
    new_slot = slot + timedelta(days=1)
    d2 = {**d, "slot_start": fmt(new_slot), "slot_end": fmt(new_slot + timedelta(minutes=30)), "previous_slot_id": "SL-0",
          "previous_slot_start": d["slot_start"]}
    publish(bus, "AppointmentRescheduled", d2)
    cons.poll_once(20)
    items = c.get("/v1/notifications/schedule", params={"appointment_id": "A-1"}, headers=ADMIN()).json()["items"]
    st = {(i["send_at"], i["status"]) for i in items}
    assert (fmt(slot - timedelta(hours=24)), "cancelled") in st and (fmt(new_slot - timedelta(hours=24)), "pending") in st
    assert len(notifs(app, template_code="appointment_rescheduled")) == 1
    publish(bus, "AppointmentCancelled", {**d2, "cancelled_by_role": "patient", "reason_code": "patient_request"})
    cons.poll_once(20)
    items = c.get("/v1/notifications/schedule", params={"appointment_id": "A-1"}, headers=ADMIN()).json()["items"]
    assert all(i["status"] == "cancelled" for i in items) and len(notifs(app, template_code="appointment_cancelled")) == 1


def test_stale_booked_after_cancel_ignored(ctx):
    c, app, bus, cons, _ = ctx
    slot, d = booked()
    t0 = utcnow() - timedelta(minutes=10)
    publish(bus, "AppointmentCancelled", {**d, "cancelled_by_role": "patient", "reason_code": "other"})
    publish(bus, "AppointmentBooked", d, occurred_at=fmt(t0))
    cons.poll_once(20)
    assert notifs(app, template_code="appointment_confirmation") == []
    with app.state.session_factory() as s:
        assert s.scalars(select(ScheduledNotification)).all() == []


def test_critical_alert_single_send_shared_key(ctx):
    c, app, bus, cons, _ = ctx
    data = {"alert_id": "CA-9", "order_id": "LO-1", "result_ref": "RS-1", "encounter_id": "E-1", "patient_id": "P-1",
            "doctor_id": "D-1", "test_code": "K", "direction": "high", "detected_at": fmt(utcnow())}
    publish(bus, "CriticalLabValueDetected", data)
    cons.poll_once(20)
    ns = notifs(app, template_code="critical_lab_alert")
    assert len(ns) == 1 and ns[0].status == "delivered" and ns[0].urgency == "urgent"
    assert ns[0].idempotency_key == "critical-CA-9"
    # the agent path (POST with the same key) returns the same notification, no second message
    r = post(c, {"recipient": {"type": "doctor", "ref": "D-1"}, "template_code": "critical_lab_alert",
                 "params": {"alert_id": "CA-9", "order_id": "LO-1", "test_code": "K"}, "urgency": "urgent"},
             key="critical-CA-9", headers=auth_headers("service", scope="notify:send"))
    assert r.json()["notification_id"] == ns[0].notification_id and len(notifs(app)) == 1
    publish(bus, "CriticalLabValueOverdue", {k: data[k] for k in ("alert_id", "order_id", "patient_id", "doctor_id",
                                                                   "test_code", "detected_at")} | {"overdue_after_min": 10})
    cons.poll_once(20)
    assert notifs(app, idempotency_key="critical-overdue-CA-9")[0].template_code == "critical_lab_overdue"


def test_other_event_consumers(ctx):
    c, app, bus, cons, fake = ctx
    publish(bus, "PatientRegistered", {"patient_id": "P-1", "payer_type": "self", "consent_recorded": True})
    publish(bus, "PatientRegistered", {"patient_id": "P-1", "payer_type": "self", "consent_recorded": False})
    publish(bus, "LabResultReady", {"result_ref": "RS-1", "order_id": "LO-1", "encounter_id": "E", "patient_id": "P-1",
                                    "doctor_id": "D-1", "tests": ["K"], "abnormal": False, "abnormal_tests": [],
                                    "critical": False, "entered_at": fmt(utcnow())})
    publish(bus, "StockBelowReorderLevel", {"drug_id": "DR-1", "category": "other", "current_stock": 1,
                                            "reorder_level": 5}, patient_id=None)
    adm = {"admission_id": "ADM-1", "patient_id": "P-1", "bed_id": "B-1", "ward_id": "W-1", "ward_type": "icu"}
    publish(bus, "PatientAdmitted", {**adm, "admitted_at": fmt(utcnow())})
    publish(bus, "PatientDischarged", {**adm, "admitted_at": fmt(utcnow()), "discharged_at": fmt(utcnow()), "stays": []})
    publish(bus, "InvoiceGenerated", {"invoice_id": "INV-1", "patient_id": "P-1", "invoice_type": "ipd",
                                      "amount_minor": 100, "currency": "INR", "line_count": 1, "payer_type": "self"})
    publish(bus, "PaymentReceived", {"payment_id": "PAY-1", "invoice_id": "INV-1", "patient_id": "P-1",
                                     "amount_minor": 1, "currency": "INR", "method": "cash", "invoice_status": "paid",
                                     "balance_minor": 0})
    cons.poll_once(50)
    got = sorted(n.template_code for n in notifs(app))
    assert got == sorted(["registration_welcome", "lab_result_ready", "stock_below_reorder", "admission_notice",
                          "discharge_notice", "invoice_ready", "payment_receipt"])
    assert all(n.status == "delivered" for n in notifs(app))


def test_patient_reads_own_only_and_list(ctx):
    c, app, *_ = ctx
    r = post(c, {"recipient": {"type": "patient", "ref": "P-1"}, "template_code": "invoice_ready",
                 "params": {"invoice_id": "I"}})
    nid = r.json()["notification_id"]
    own, other = auth_headers("patient", "P-1"), auth_headers("patient", "P-2")
    g = c.get(f"/v1/notifications/{nid}", headers=own)
    assert g.status_code == 200 and "rendered_body" not in g.json()
    assert c.get(f"/v1/notifications/{nid}", headers=other).status_code == 403
    assert c.get("/v1/notifications/NTF-x", headers=own).status_code == 404
    assert c.get("/v1/notifications", headers=own).json()["total"] == 1
    assert c.get("/v1/notifications", headers=other).json()["total"] == 0
    assert c.get("/v1/notifications", params={"patient_id": "P-1"}, headers=other).status_code == 403
    assert c.get("/v1/notifications", params={"status": "delivered", "template_code": "invoice_ready"},
                 headers=ADMIN()).json()["total"] == 1
    assert c.get("/v1/notifications", headers=auth_headers("doctor")).status_code == 403
    assert c.get("/v1/audit", headers=ADMIN()).json()["total"] >= 2
