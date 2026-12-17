"""Patient seed (05 section 7.2/7.4). Idempotent; run: python -m services.patient.app.seed

200 synthetic patients, Faker('en_IN') seeded with 20261217, deterministic ids P-1001..P-1200:
  PAT_01..PAT_10 = P-1001..P-1010 (login patient01..patient10)      PAT_A = P-1001, PAT_B = P-1002
  PAT_DERM = P-1011 (login patient1)   PAT_PENICILLIN = P-1012   PAT_CRITICAL = P-1013   PAT_PEDIATRIC = P-1014
  PAT_CLAIM_GAPS = P-1015 (POL-10000015)  PAT_INSURED_OK = P-1016 (POL-10000016)  PAT_NO_POLICY = P-1017
  PAT_EXPIRED_POLICY = P-1018 (POL-10000018)  PAT_SMS_FAIL = P-1019 (+919000010000)
  PAT_DUP_SOURCE = P-1020 (Meera Iyer, 1988-03-14, +919000012345)
  canaries CANARY_1..CANARY_5 = P-1021..P-1025 (names/phones of 05 section 7.2)
  PAT_21..PAT_60 = P-1026..P-1065 (PAT_n = P-(1005+n)); the rest are plain patients up to P-1200.
Phones are synthetic (+9190000xxxxx), e-mails use example.org. A PatientRegistered event is added to the outbox
for each newly created patient (billing/emr/notification consumers create their rows from it).
Fixture keys are written to .work/fixtures/patient.json.
"""
from __future__ import annotations

import json
import random
from datetime import date

from sqlalchemy.orm import Session

from common import config
from common.db import create_all, make_engine, make_session_factory, utcnow
from common.events.outbox import add_event

from . import logic
from .models import Patient, PatientInsurance

SEED = 20261217
SERVICE = "patient-service"
TOTAL = 200
CANARIES = [("Zorbin Quillfeather", "+919000070001"), ("Marnie Oddspruce", "+919000070002"),
            ("Tavish Brambleton", "+919000070003"), ("Ilsa Moonwhistle", "+919000070004"),
            ("Quentin Dapplegrey", "+919000070005")]

_SPECIAL = {  # index -> (fixture key, overrides)
    11: ("PAT_DERM", {}),
    12: ("PAT_PENICILLIN", {}),
    13: ("PAT_CRITICAL", {}),
    14: ("PAT_PEDIATRIC", {"date_of_birth": date(2022, 6, 15)}),
    15: ("PAT_CLAIM_GAPS", {"ins": ("SynthCare", "POL-10000015", date(2026, 1, 1), date(2027, 12, 31))}),
    16: ("PAT_INSURED_OK", {"ins": ("SynthCare", "POL-10000016", date(2026, 1, 1), date(2027, 12, 31))}),
    17: ("PAT_NO_POLICY", {}),
    18: ("PAT_EXPIRED_POLICY", {"ins": ("SynthCare", "POL-10000018", date(2024, 1, 1), date(2025, 12, 31))}),
    19: ("PAT_SMS_FAIL", {"phone": "+919000010000", "email": None, "preferred_channel": "sms"}),
    20: ("PAT_DUP_SOURCE", {"full_name": "Meera Iyer", "date_of_birth": date(1988, 3, 14),
                            "phone": "+919000012345"}),
}


def _fixture_key(i: int) -> str | None:
    if i <= 10:
        return f"PAT_{i:02d}"
    if i in _SPECIAL:
        return _SPECIAL[i][0]
    if 21 <= i <= 25:
        return f"CANARY_{i - 20}"
    if 26 <= i <= 65:
        return f"PAT_{i - 5}"
    return None


def seed(session: Session) -> dict[str, str]:
    from faker import Faker
    Faker.seed(SEED)
    fake = Faker("en_IN")
    rng = random.Random(SEED)
    fixtures: dict[str, str] = {}
    for i in range(1, TOTAL + 1):
        pid = f"P-{1000 + i}"
        # always draw from the generators so values are a pure function of the index
        name = fake.name()
        dob = date(1950, 1, 1).fromordinal(date(1950, 1, 1).toordinal() + rng.randint(0, 365 * 60))
        sex = rng.choice(["female", "male", "other"])
        phone = f"+9190000{20000 + i:05d}"
        email = f"patient{i}@example.org"
        channel = rng.choice(["sms", "sms", "email"])
        addr = {"line1": fake.street_address()[:190], "line2": None, "city": fake.city(),
                "state": fake.state(), "postal_code": str(fake.postcode())}
        ins_tuple = (("MockCare", f"POL-{10000100 + i}", date(2026, 1, 1), date(2027, 12, 31))
                     if i % 3 == 0 and i > 25 else None)
        o: dict = {}
        key = _fixture_key(i)
        if i in _SPECIAL:
            o = _SPECIAL[i][1]
        if 21 <= i <= 25:
            name, phone = CANARIES[i - 21]
        name, dob = o.get("full_name", name), o.get("date_of_birth", dob)
        phone, email = o.get("phone", phone), (o["email"] if "email" in o else email)
        channel = o.get("preferred_channel", channel)
        ins_tuple = o.get("ins", ins_tuple)
        if key:
            fixtures[key] = pid
        if session.get(Patient, pid) is not None:
            continue
        now = utcnow()
        session.add(Patient(
            patient_id=pid, full_name=name, name_key=logic.name_key(name), date_of_birth=dob, sex=sex, phone=phone,
            email=email, address_json=json.dumps(addr), preferred_channel=channel, preferred_language="en",
            emergency_contacts_json="[]", dup_key=logic.dup_key(name, dob, phone), status="active",
            consent_data_processing=True, consent_notifications=True, consent_ai_assistance=True,
            consent_preference_storage=False, consent_updated_at=now, consent_updated_by_sub="seed",
            created_by_sub="seed", created_at=now, updated_at=now))
        session.flush()
        if ins_tuple:
            insurer, pol, vfrom, vto = ins_tuple
            session.add(PatientInsurance(patient_id=pid, insurer=insurer, policy_id=pol, valid_from=vfrom,
                                         valid_to=vto, sum_insured_minor=50000000, status="ACTIVE",
                                         updated_at=now, updated_by_sub="seed"))
        add_event(session, "PatientRegistered",
                  {"patient_id": pid, "payer_type": "insured" if ins_tuple else "self", "consent_recorded": True},
                  patient_id=pid, producer=SERVICE, correlation_id="c-seed-patient")
    session.commit()
    return fixtures


def main() -> None:
    eng = make_engine(SERVICE)
    create_all(eng)
    with make_session_factory(eng)() as s:
        fx = seed(s)
    d = config.work_dir("fixtures", "patient.json")
    d.write_text(json.dumps(fx, indent=1))
    print(f"patient seed ok: {len(fx)} fixture keys, {TOTAL} patients")


if __name__ == "__main__":
    main()
