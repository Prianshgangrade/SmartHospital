"""Doctor-staff seed (05 section 7.2/7.4). Idempotent; run: python -m services.doctor_staff.app.seed

Departments DEP-0001..DEP-0008 in order: GENMED, DERM, CARD, ORTHO, PAED, ENT, GYN, EMER (fixtures DEPT_<code>).
20 doctors D-1001..D-1020 in seed order (identity users doctor1..doctor20 are bound to them in this order):
  GENMED D-1001..1004, DERM D-1005..1006, CARD D-1007..1009, ORTHO D-1010..1011, PAED D-1012..1014,
  ENT D-1015..1016, GYN D-1017..1018, EMER D-1019..1020.
Fixtures: DOC_GENMED_1 = D-1001 (user doctor1), DOC_DERM_1 = D-1005 (available EVERY day incl. Sunday 09:00-13:00
local -> 8 free slots tomorrow morning), DOC_DERM_2 = D-1006, DOC_CARD_1 = D-1007, DOC_PAED_1 = D-1012.
Default weekly windows Mon-Sat 09:00-13:00 + 14:00-17:00 local; EMER every day 08:00-20:00.
Slots: 30-minute FREE slots, 14 days ahead (re-run to extend the horizon). Faker('en_IN') seed 20261217.
Fixture keys are written to .work/fixtures/doctor_staff.json.
"""
from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy.orm import Session

from common import config
from common.db import create_all, make_engine, make_session_factory, utcnow

from . import logic
from .api import generate_slots, replace_availability
from .models import Department, Doctor

SEED = 20261217
DEPTS = [("GENMED", "General Medicine"), ("DERM", "Dermatology"), ("CARD", "Cardiology"),
         ("ORTHO", "Orthopaedics"), ("PAED", "Paediatrics"), ("ENT", "ENT"), ("GYN", "Gynaecology"),
         ("EMER", "Emergency")]
COUNTS = {"GENMED": 4, "DERM": 2, "CARD": 3, "ORTHO": 2, "PAED": 3, "ENT": 2, "GYN": 2, "EMER": 2}
HORIZON_DAYS = 14


def default_windows() -> list[dict]:
    w = []
    for d in range(6):
        w += [{"weekday": d, "start": "09:00", "end": "13:00"}, {"weekday": d, "start": "14:00", "end": "17:00"}]
    return w


def seed(session: Session) -> dict[str, str]:
    from faker import Faker
    Faker.seed(SEED)
    fake = Faker("en_IN")
    fx: dict[str, str] = {}
    dep_ids: dict[str, str] = {}
    for i, (code, name) in enumerate(DEPTS, 1):
        did = f"DEP-{i:04d}"
        dep_ids[code] = did
        fx[f"DEPT_{code}"] = did
        if session.get(Department, did) is None:
            session.add(Department(department_id=did, code=code, name=name, description=f"{name} department",
                                   active=True, created_at=utcnow()))
    session.flush()
    n = 0
    per_dept: dict[str, int] = {}
    for code, _ in DEPTS:
        for _k in range(COUNTS[code]):
            n += 1
            per_dept[code] = per_dept.get(code, 0) + 1
            did = f"D-{1000 + n}"
            name = "Dr. " + fake.name()
            phone = f"+9190000{30000 + n:05d}"
            fx[f"DOC_{code}_{per_dept[code]}"] = did
            if session.get(Doctor, did) is None:
                now = utcnow()
                session.add(Doctor(doctor_id=did, full_name=name, department_id=dep_ids[code],
                                   specialty=dict(DEPTS)[code], slot_minutes=30, email=f"doctor{n}@example.org",
                                   phone=phone, active=True, created_at=now, updated_at=now))
                session.flush()
                if code == "EMER":
                    wins = [{"weekday": d, "start": "08:00", "end": "20:00"} for d in range(7)]
                elif code == "DERM" and per_dept[code] == 1:
                    wins = [{"weekday": d, "start": "09:00", "end": "13:00"} for d in range(7)]
                else:
                    wins = default_windows()
                replace_availability(session, did, wins)
    session.flush()
    today = logic.now_utc().date()
    generate_slots(session, None, today, today + timedelta(days=HORIZON_DAYS))
    session.commit()
    return fx


def main() -> None:
    eng = make_engine("doctor-staff-service")
    create_all(eng)
    with make_session_factory(eng)() as s:
        fx = seed(s)
    config.work_dir("fixtures", "doctor_staff.json").write_text(json.dumps(fx, indent=1))
    print(f"doctor_staff seed ok: {len(fx)} fixture keys")


if __name__ == "__main__":
    main()
