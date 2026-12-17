"""Synthetic fixtures owned by the appointment service (05 section 7.4). Idempotent; run: python -m services.appointment.app.seed

The appointment service owns no master reference data (slots, doctors and patients live in other services), so
the seed creates only history/waiting-list rows with stable symbolic keys. Ids are deterministic (Faker seed 1234):

  APPT_HIST_DONE_n   (n=1..8)  A-HD0000n : completed appointments, last 7 days, DOC_DERM_1 (D-SEED1), wait 5..40 min
  APPT_HIST_NOSHOW_n (n=1..3)  A-HN0000n : no_show appointments, last 7 days (no-show rate for ap14 / ops brief)
  APPT_HIST_CANCEL_1           A-HC00001 : cancelled appointment
  WAIT_PAT_A                   WL-SEED01 : waiting entry of PAT_A (P-SEED01), department DEP_DERM (DEP-SEED1)

Department/doctor ids use the `*-SEED*` placeholders because this service never validates them against doctor_staff
for history rows; re-point the constants below if the doctor_staff seed uses other ids.
"""
from __future__ import annotations

from datetime import timedelta

from faker import Faker

from common.db import create_all, make_engine, make_session_factory, session_scope, utcnow
from services.appointment.app.models import Appointment, WaitingEntry

DEPT_DERM = "DEP-SEED1"
DOC_DERM_1 = "D-SEED1"
PAT_A = "P-SEED01"


def seed(sf=None) -> dict:
    """Insert fixtures when absent. Returns {'created': n}."""
    if sf is None:
        engine = make_engine("appointment-service")
        create_all(engine)
        sf = make_session_factory(engine)
    fake = Faker()
    Faker.seed(1234)
    fake.seed_instance(1234)
    now = utcnow().replace(minute=0, second=0, microsecond=0)
    created = 0
    with session_scope(sf) as s:
        def add(aid, status, days_ago, hour, **kw):
            nonlocal created
            if s.get(Appointment, aid):
                return
            start = now - timedelta(days=days_ago, hours=0) - timedelta(hours=now.hour - hour)
            row = dict(appointment_id=aid, patient_id=f"P-{100000 + created}", doctor_id=DOC_DERM_1,
                       department_id=DEPT_DERM, department_code="DERM", slot_id=f"SL-{aid[2:]}", slot_start=start,
                       slot_end=start + timedelta(minutes=30), kind="scheduled", status=status, channel="portal",
                       reason=fake.sentence(nb_words=3)[:200], created_by_sub="seed", created_at=start - timedelta(days=2))
            row.update(kw)
            s.add(Appointment(**row))
            created += 1

        for n in range(1, 9):
            start = now - timedelta(days=n % 7 + 1)
            add(f"A-HD0000{n}", "completed", n % 7 + 1, now.hour, checked_in_at=start - timedelta(minutes=45),
                consultation_started_at=start - timedelta(minutes=45 - 5 * n), completed_at=start + timedelta(minutes=20),
                version=4)
        for n in range(1, 4):
            add(f"A-HN0000{n}", "no_show", n + 1, now.hour, version=2)
        add("A-HC00001", "cancelled", 3, now.hour, cancelled_at=now - timedelta(days=4),
            cancel_reason_code="patient_request", cancelled_by_role="patient", version=2)
        if not s.get(WaitingEntry, "WL-SEED01"):
            today = now.date()
            s.add(WaitingEntry(waiting_id="WL-SEED01", patient_id=PAT_A, department_id=DEPT_DERM,
                               earliest_date=today, latest_date=today + timedelta(days=14), status="waiting"))
            created += 1
    return {"created": created}


if __name__ == "__main__":
    print(seed())
