"""One small test per endpoint group / rule / state transition (T1 in test_t1_parallel.py)."""
from datetime import timedelta

from sqlalchemy import select

from common import metrics
from common.db import AuditLog, Outbox, session_scope, utcnow
from services.appointment.app import logic, scheduler
from services.appointment.app.models import Appointment, WaitingEntry

from .conftest import H


def events(app, etype=None):
    import json
    with session_scope(app.state.session_factory) as s:
        rows = s.scalars(select(Outbox).order_by(Outbox.id)).all()
        evs = [json.loads(r.payload_json) for r in rows]
    return [e for e in evs if etype is None or e["event_type"] == etype]


def set_appt(app, aid, **kw):
    with session_scope(app.state.session_factory) as s:
        a = s.get(Appointment, aid)
        for k, v in kw.items():
            setattr(a, k, v)


def test_search_slots_ap1(client):
    r = client.get("/v1/appointments/slots", params={"department_id": "DEP-1", "date": "2030-01-01", "limit": 3},
                   headers=H("patient", "P-1"))
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 3 and body["total"] == 7
    assert set(body["items"][0]) == {"slot_id", "doctor_id", "doctor_name", "department_id", "department_name",
                                     "start", "end"}
    assert client.get("/v1/appointments/slots", params={"date": "2030-01-01"},
                      headers=H("patient", "P-1")).status_code == 400


def test_book_ap2_event_metric_and_replay(client, app, book):
    r = book()
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["status"] == "booked" and a["type"] == "scheduled" and a["channel"] == "reception"
    assert a["version"] == 1 and a["slot_id"] == "SL-1" and a["check_in_at"] is None
    ev = events(app, "AppointmentBooked")
    assert len(ev) == 1 and ev[0]["data"]["channel"] == "reception"
    assert ev[0]["data"]["department_code"] == "DERM" and "reason" not in ev[0]["data"]
    assert metrics.get_total("sh.appointments.booked", channel="reception", department="DERM") == 1
    # replay with same key + body -> stored response, no second booking
    h = H("receptionist", key="same-key")
    body = {"patient_id": "P-1", "slot_id": "SL-2"}
    r1 = client.post("/v1/appointments", json=body, headers=h)
    r2 = client.post("/v1/appointments", json=body, headers=h)
    assert r1.status_code == r2.status_code == 201
    assert r2.headers["Idempotent-Replay"] == "true" and r2.json() == r1.json()
    r3 = client.post("/v1/appointments", json={**body, "slot_id": "SL-3"}, headers=h)
    assert r3.status_code == 422 and r3.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_book_requires_key_and_validates(client):
    h = H("receptionist")
    assert client.post("/v1/appointments", json={"patient_id": "P-1", "slot_id": "SL-1"},
                       headers=h).status_code == 400
    h["Idempotency-Key"] = "k"
    r = client.post("/v1/appointments", json={"patient_id": "P-1", "slot_id": "SL-1", "x": 1}, headers=h)
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_book_rules_and_channel(client, book, ds):
    assert book(slot="SL-99").status_code == 404
    ds.slots["SL-4"]["status"] = "blocked"
    assert book(slot="SL-4").json()["error"]["code"] == "SLOT_NOT_AVAILABLE"
    ds.add("SL-PAST", "D-1", utcnow() - timedelta(hours=1))
    assert book(slot="SL-PAST").json()["error"]["code"] == "SLOT_NOT_AVAILABLE"
    assert book(slot="SL-1").status_code == 201
    r = book(slot="SL-1", patient="P-2")
    assert r.status_code == 409 and r.json()["error"]["code"] == "DB_CONFLICT"
    # same patient, same instant (other doctor) -> patient_overlap
    ds.add("SL-X", "D-2", logic.parse_ts(ds.slots["SL-1"]["start"]))
    r = book(slot="SL-X")
    assert r.status_code == 409 and r.json()["error"]["details"]["rule"] == "patient_overlap"
    # agent channel from X-Via-Agent
    r = book(slot="SL-2", **{"X-Via-Agent": "concierge"})
    assert r.json()["channel"] == "agent"
    assert metrics.get_total("sh.appointments.booked", channel="agent") == 1


def test_patient_scope_and_list_get_ap3_ap4(client, book, app):
    a = book(slot="SL-1", patient="P-1").json()
    book(slot="SL-2", patient="P-2")
    # patient may not book for someone else, nor read someone else's appointment
    r = client.post("/v1/appointments", json={"patient_id": "P-2", "slot_id": "SL-3"},
                    headers=H("patient", "P-1", key="x"))
    assert r.status_code == 403
    assert client.get(f"/v1/appointments/{a['appointment_id']}", headers=H("patient", "P-2")).status_code == 403
    assert client.get(f"/v1/appointments/{a['appointment_id']}", headers=H("patient", "P-1")).status_code == 200
    assert client.get("/v1/appointments/A-nope1", headers=H("doctor")).status_code == 404
    r = client.get("/v1/appointments", headers=H("patient", "P-1"))
    assert r.json()["total"] == 1 and r.json()["items"][0]["patient_id"] == "P-1"
    assert client.get("/v1/appointments", params={"patient_id": "P-2"}, headers=H("patient", "P-1")).status_code == 403
    r = client.get("/v1/appointments", headers=H("administrator"))
    assert r.json()["total"] == 2 and {"items", "page", "page_size", "total"} <= set(r.json())
    with session_scope(app.state.session_factory) as s:
        assert s.scalars(select(AuditLog).where(AuditLog.action == "read")).first() is not None
        assert s.scalars(select(AuditLog).where(AuditLog.action == "write")).first() is not None


def test_reschedule_ap5(client, book, app):
    a = book(slot="SL-1").json()
    aid = a["appointment_id"]
    h = H("receptionist")
    r = client.put(f"/v1/appointments/{aid}", json={"slot_id": "SL-3", "version": 1}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["slot_id"] == "SL-3" and r.json()["version"] == 2
    ev = events(app, "AppointmentRescheduled")
    assert len(ev) == 1 and ev[0]["data"]["previous_slot_id"] == "SL-1" and ev[0]["data"]["slot_id"] == "SL-3"
    assert client.put(f"/v1/appointments/{aid}", json={"slot_id": "SL-3"}, headers=h).json()["error"]["code"] == \
        "RULE_VIOLATION"  # same slot
    assert client.put(f"/v1/appointments/{aid}", json={"slot_id": "SL-4", "version": 1},
                      headers=h).json()["error"]["code"] == "DB_CONFLICT"
    assert client.put(f"/v1/appointments/{aid}", json={"slot_id": "SL-30"}, headers=h).status_code == 422  # dept
    # old slot is free again for others
    assert book(slot="SL-1", patient="P-9").status_code == 201


def test_reschedule_limit_and_state(client, book, app):
    aid = book(slot="SL-1").json()["appointment_id"]
    h = H("receptionist")
    set_appt(app, aid, reschedule_count=3)
    r = client.put(f"/v1/appointments/{aid}", json={"slot_id": "SL-2"}, headers=h)
    assert r.status_code == 422 and r.json()["error"]["details"]["rule"] == "reschedule_limit"
    set_appt(app, aid, status="checked_in")
    assert client.put(f"/v1/appointments/{aid}", json={"slot_id": "SL-2"}, headers=h).status_code == 409


def test_cancel_ap6_and_waiting_offer(client, book, app):
    # waiting-list patient is offered the freed slot (T1 acceptance)
    aid = book(slot="SL-1", patient="P-1").json()["appointment_id"]
    w = client.post("/v1/waiting-list", headers=H("receptionist"), json={
        "patient_id": "P-2", "department_id": "DEP-1", "from_date": "2020-01-01", "to_date": "2020-01-20"})
    assert w.status_code == 201 and w.json()["status"] == "waiting"
    # window outside slot date -> no offer on first cancel
    r = client.post(f"/v1/appointments/{aid}/cancel", json={"reason": "busy"}, headers=H("receptionist"))
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and r.json()["waitlist_offer"] is None
    # widen the window then cancel another
    wid = w.json()["waiting_id"]
    with session_scope(app.state.session_factory) as s:
        e = s.get(WaitingEntry, wid)
        e.earliest_date, e.latest_date = utcnow().date(), utcnow().date() + timedelta(days=20)
    aid2 = book(slot="SL-2", patient="P-3").json()["appointment_id"]
    r = client.post(f"/v1/appointments/{aid2}/cancel", headers=H("patient", "P-3"))
    off = r.json()["waitlist_offer"]
    assert off["status"] == "offered" and off["patient_id"] == "P-2" and off["offered_slot_id"] == "SL-2"
    ev = events(app, "AppointmentCancelled")[-1]
    assert ev["data"]["waitlist_offer"]["entry_id"] == wid and ev["data"]["reason_code"] == "patient_request"
    assert "reason" not in ev["data"]
    assert client.post(f"/v1/appointments/{aid2}/cancel", headers=H("receptionist")).status_code == 409
    # accept -> booked for P-2 with AppointmentBooked
    r = client.post(f"/v1/waiting-list/{wid}/accept", headers=H("patient", "P-2"))
    assert r.status_code == 201 and r.json()["slot_id"] == "SL-2" and r.json()["patient_id"] == "P-2"
    assert client.get("/v1/waiting-list", headers=H("receptionist"), params={"status": "booked"}).json()["total"] == 1
    assert client.post(f"/v1/waiting-list/{wid}/accept", headers=H("patient", "P-2")).status_code == 409


def test_checkin_ap7_start_complete_ap9_ap10(client, book, app):
    aid = book(slot="SL-1").json()["appointment_id"]
    rc = H("receptionist")
    r = client.post(f"/v1/appointments/{aid}/checkin", headers=rc)  # slot is 2 days ahead
    assert r.status_code == 422 and r.json()["error"]["code"] == "RULE_VIOLATION"
    set_appt(app, aid, slot_start=utcnow() - timedelta(minutes=5), slot_end=utcnow() + timedelta(minutes=25))
    assert client.post(f"/v1/appointments/{aid}/checkin", headers=H("patient", "P-1")).status_code == 403
    r = client.post(f"/v1/appointments/{aid}/checkin", headers=rc)
    assert r.status_code == 200 and r.json()["status"] == "checked_in" and r.json()["check_in_at"]
    ev = events(app, "PatientCheckedIn")
    assert len(ev) == 1 and ev[0]["data"]["walk_in"] is False
    assert client.post(f"/v1/appointments/{aid}/checkin", headers=rc).status_code == 409
    assert client.post(f"/v1/appointments/{aid}/cancel", headers=rc).status_code == 409  # checked_in -> cancelled no
    assert client.post(f"/v1/appointments/{aid}/complete", headers=H("doctor")).status_code == 409
    assert client.post(f"/v1/appointments/{aid}/start", headers=rc).status_code == 403
    r = client.post(f"/v1/appointments/{aid}/start", headers=H("nurse"))
    assert r.status_code == 200 and r.json()["status"] == "in_consultation" and r.json()["consult_started_at"]
    assert len(metrics.get_observations("sh.opd.wait_ms", department="DERM")) == 1
    r = client.post(f"/v1/appointments/{aid}/complete", headers=H("doctor"))
    assert r.status_code == 200 and r.json()["status"] == "completed" and r.json()["version"] == 4


def test_walk_in_ap8(client, app, ds):
    h = H("receptionist")
    body = {"patient_id": "P-5", "department_id": "DEP-1", "doctor_id": "D-1"}
    r = client.post("/v1/appointments/walk-in", json=body, headers=h)
    assert r.status_code == 201
    a = r.json()
    assert a["type"] == "walk_in" and a["slot_id"] is None and a["status"] == "checked_in"
    assert [e["event_type"] for e in events(app)] == ["PatientCheckedIn"]
    assert events(app)[0]["data"]["walk_in"] is True
    assert client.post("/v1/appointments/walk-in", json={**body, "doctor_id": "D-9"}, headers=h).status_code == 404
    assert client.post("/v1/appointments/walk-in", json={**body, "department_id": "DEP-2"},
                       headers=h).status_code == 422
    assert client.post("/v1/appointments/walk-in", json=body, headers=H("patient", "P-5")).status_code == 403


def test_waiting_list_ap11_ap12_ap13_ap16(client):
    rc = H("receptionist")
    body = {"patient_id": "P-1", "department_id": "DEP-1", "from_date": "2030-01-01", "to_date": "2030-01-10"}
    assert client.post("/v1/waiting-list", json={**body, "to_date": "2030-03-01"}, headers=rc).status_code == 422
    assert client.post("/v1/waiting-list", json={**body, "patient_id": "P-2"},
                       headers=H("patient", "P-1")).status_code == 403
    r = client.post("/v1/waiting-list", json=body, headers=rc)
    assert r.status_code == 201 and r.json()["doctor_id"] is None and r.json()["offered_slot_id"] is None
    assert client.post("/v1/waiting-list", json=body, headers=rc).status_code == 409  # duplicate active
    wid = r.json()["waiting_id"]
    assert client.get("/v1/waiting-list", headers=H("patient", "P-1")).json()["total"] == 1
    assert client.get("/v1/waiting-list", headers=H("patient", "P-2")).json()["total"] == 0
    assert client.post(f"/v1/waiting-list/{wid}/decline", headers=rc).status_code == 409  # not offered
    assert client.delete(f"/v1/waiting-list/{wid}", headers=H("patient", "P-2")).status_code == 403
    assert client.delete(f"/v1/waiting-list/{wid}", headers=rc).status_code == 204
    assert client.delete(f"/v1/waiting-list/{wid}", headers=rc).status_code == 409
    assert client.delete("/v1/waiting-list/WL-nope1", headers=rc).status_code == 404


def test_decline_offers_onward(client, book, app):
    w1 = client.post("/v1/waiting-list", headers=H("receptionist"), json={
        "patient_id": "P-2", "department_id": "DEP-1", "from_date": str(utcnow().date()),
        "to_date": str(utcnow().date() + timedelta(days=10))}).json()["waiting_id"]
    w2 = client.post("/v1/waiting-list", headers=H("receptionist"), json={
        "patient_id": "P-3", "department_id": "DEP-1", "from_date": str(utcnow().date()),
        "to_date": str(utcnow().date() + timedelta(days=10))}).json()["waiting_id"]
    aid = book(slot="SL-1", patient="P-1").json()["appointment_id"]
    client.post(f"/v1/appointments/{aid}/cancel", headers=H("receptionist"))
    r = client.post(f"/v1/waiting-list/{w1}/decline", headers=H("patient", "P-2"))
    assert r.status_code == 200 and r.json()["status"] == "declined"
    got = client.get("/v1/waiting-list", headers=H("receptionist"), params={"patient_id": "P-3"}).json()["items"][0]
    assert got["waiting_id"] == w2 and got["status"] == "offered" and got["offered_slot_id"] == "SL-1"


def test_offer_expiry_and_noshow_job(client, book, app):
    sf = app.state.session_factory
    # waiting-list offer expires, accept after expiry -> 409 SLOT_NOT_AVAILABLE
    w = client.post("/v1/waiting-list", headers=H("receptionist"), json={
        "patient_id": "P-2", "department_id": "DEP-1", "from_date": str(utcnow().date()),
        "to_date": str(utcnow().date() + timedelta(days=10))}).json()["waiting_id"]
    aid = book(slot="SL-1").json()["appointment_id"]
    client.post(f"/v1/appointments/{aid}/cancel", headers=H("receptionist"))
    with session_scope(sf) as s:
        s.get(WaitingEntry, w).offer_expires_at = utcnow() - timedelta(minutes=1)
    r = client.post(f"/v1/waiting-list/{w}/accept", headers=H("receptionist"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "SLOT_NOT_AVAILABLE"
    assert scheduler.run_offers(sf) == 1
    assert client.get("/v1/waiting-list", headers=H("receptionist")).json()["items"][0]["status"] == "expired"
    # no-show: booked, slot ended > grace ago, never checked in
    n1 = book(slot="SL-2", patient="P-7").json()["appointment_id"]
    n2 = book(slot="SL-3", patient="P-8").json()["appointment_id"]
    old = utcnow() - timedelta(hours=2)
    set_appt(app, n1, slot_start=old, slot_end=old + timedelta(minutes=30))
    set_appt(app, n2, slot_start=old, slot_end=old + timedelta(minutes=30), status="checked_in",
             checked_in_at=old)
    assert scheduler.run_noshow(sf) == 1
    assert scheduler.run_noshow(sf) == 0  # idempotent
    assert client.get(f"/v1/appointments/{n1}", headers=H("administrator")).json()["status"] == "no_show"
    ev = events(app, "AppointmentNoShow")
    assert len(ev) == 1 and ev[0]["data"]["appointment_id"] == n1
    assert metrics.get_total("sh.appointments.noshow", department="DERM") == 1
    assert client.post(f"/v1/appointments/{n1}/checkin", headers=H("receptionist")).status_code == 409


def test_waiting_times_ap14(client, book, app):
    aid = book(slot="SL-1").json()["appointment_id"]
    now = utcnow()
    set_appt(app, aid, status="in_consultation", slot_start=now, slot_end=now + timedelta(minutes=30),
             checked_in_at=now - timedelta(minutes=20), consultation_started_at=now - timedelta(minutes=10))
    r = client.get("/v1/appointments/waiting-times", headers=H("administrator"))
    assert r.status_code == 200
    b = r.json()
    assert set(b) == {"window", "overall", "departments", "no_show_risk"}
    assert b["overall"]["checked_in"] == 1 and b["overall"]["avg_wait_min"] == 10.0
    assert b["departments"][0]["department_id"] == "DEP-1"
    assert client.get("/v1/appointments/waiting-times", headers=H("receptionist")).status_code == 403
    svc = {"Authorization": "Bearer " + __import__("common.testing", fromlist=["x"]).mint_token(
        "service", scope="ops:read")}
    assert client.get("/v1/appointments/waiting-times", headers=svc).status_code == 200


def test_logic_rules():
    assert logic.derive_channel("patient", None) == "portal"
    assert logic.derive_channel("patient", "concierge") == "agent"
    assert logic.derive_channel("receptionist", None) == "reception"
    assert logic.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 90) == 9
    assert logic.percentile([], 90) is None
    now = utcnow()
    assert logic.no_show_due("booked", None, now - timedelta(minutes=31), now)
    assert not logic.no_show_due("booked", None, now - timedelta(minutes=29), now)
    assert not logic.no_show_due("checked_in", now, now - timedelta(hours=3), now)
    assert logic.slot_bookable(now + timedelta(hours=1), now) and not logic.slot_bookable(now + timedelta(minutes=5), now)


def test_seed_idempotent(app):
    from services.appointment.app.seed import seed
    first = seed(app.state.session_factory)["created"]
    assert first == 13 and seed(app.state.session_factory)["created"] == 0
