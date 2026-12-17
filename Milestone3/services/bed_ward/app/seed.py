"""Synthetic fixtures owned by bed_ward (05 section 7). Idempotent. Run: python -m services.bed_ward.app.seed

Stable symbolic fixture keys (master): WARD_GEN_A, WARD_GEN_B, WARD_ICU, WARD_PAED, WARD_PVT (wards; name =
"General Ward A", ...) and beds labelled <CODE>-B01..B08 (BED_GEN_A_1 = label GEN_A-B01), all `available`.
Ids are fixed (W-GENA ...) so tests/other services can reference them. No patient data is created here.
"""
from __future__ import annotations

from sqlalchemy import select

from common.db import create_all, make_engine, make_session_factory, session_scope
from services.bed_ward.app.models import Bed, Ward

WARDS = [("GEN_A", "General Ward A", "general"), ("GEN_B", "General Ward B", "general"),
         ("ICU", "Intensive Care Unit", "icu"), ("PAED", "Paediatric Ward", "paediatric"),
         ("PVT", "Private Ward", "private")]
FIXTURE_KEYS = {f"WARD_{c}": f"W-{c.replace('_', '')}" for c, _n, _t in WARDS}
FIXTURE_KEYS["BED_GEN_A_1"] = "B-GENA01"


def seed(session_factory=None) -> dict:
    if session_factory is None:
        eng = make_engine("bed-ward-service")
        create_all(eng)
        session_factory = make_session_factory(eng)
    created = 0
    with session_scope(session_factory) as s:
        for code, name, wtype in WARDS:
            wid = f"W-{code.replace('_', '')}"
            if s.get(Ward, wid) is None and not s.scalar(select(Ward).where(Ward.name == name)):
                s.add(Ward(ward_id=wid, code=code, name=name, ward_type=wtype))
                created += 1
            for i in range(1, 9):
                label = f"{code}-B{i:02d}"
                bid = f"B-{code.replace('_', '')}{i:02d}"
                if s.get(Bed, bid) is None and not s.scalar(select(Bed).where(Bed.label == label)):
                    s.add(Bed(bed_id=bid, ward_id=wid, label=label, status="available"))
                    created += 1
    return {"created": created, "fixtures": FIXTURE_KEYS}


if __name__ == "__main__":
    print(seed())
