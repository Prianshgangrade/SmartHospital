"""Idempotent EMR seed (05 section 7.4): allergy fixtures. Faker seed fixed (20261217).

Fixture keys (symbolic -> id): the EMR seed writes the allergy of `PAT_PENICILLIN` (Penicillin, class PENICILLIN,
severe) for the patient id found in env SEED_PAT_PENICILLIN (default `P-PENICILLIN`). Ids are written to
.work/emr_fixtures.json as {fixture_key: id}. Run: python -m services.emr.app.seed
"""
from __future__ import annotations

import json

from faker import Faker
from sqlalchemy import select

from common import config
from common.db import create_all, make_engine, make_session_factory, new_id, session_scope

from . import models as m

SEED = 20261217
Faker.seed(SEED)


def seed(session_factory=None) -> dict:
    if session_factory is None:
        eng = make_engine("emr-service")
        create_all(eng)
        session_factory = make_session_factory(eng)
    patient = config.get("SEED_PAT_PENICILLIN", "P-PENICILLIN")
    fixtures: dict = {}
    with session_scope(session_factory) as s:
        a = s.scalars(select(m.AllergyRow).where(m.AllergyRow.patient_id == patient,
                                                 m.AllergyRow.substance == "Penicillin")).first()
        if a is None:
            a = m.AllergyRow(allergy_id=new_id("AL-"), patient_id=patient, substance="Penicillin",
                             drug_class="PENICILLIN", reaction="Rash and swelling", severity="severe",
                             status="active", recorded_by_sub="seed")
            s.add(a)
        fixtures["ALLERGY_PAT_PENICILLIN"] = a.allergy_id
    try:
        p = config.work_dir("emr_fixtures.json")
        p.write_text(json.dumps(fixtures, indent=1))
    except Exception:
        pass
    return fixtures


if __name__ == "__main__":
    print(json.dumps(seed()))
