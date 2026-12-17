"""Billing seed (05 4.10 / 7.4). Idempotent: `python -m services.billing.app.seed`.

Creates the 40-entry tariff and one fixture invoice for the claim-gaps patient (T7):
  PAT_CLAIM_GAPS      = patient_id P-CLAIMGAP   (insurance comes from patient-service; no claim documents attached)
  ADM_CLAIM_GAPS      = ADM-SEEDGAP             (admitted/discharged through the same handlers the consumers use)
  INV_CLAIM_GAPS      = the auto-generated ipd invoice of ADM-SEEDGAP (lookup: GET /v1/invoices?patient_id=P-CLAIMGAP)
Tariff codes follow 05 4.10 (CONS-*, BED-*, LAB-<code>, LAB-GENERIC, PROC-*); medicine lines are priced from the event.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select

from common.db import create_all, make_engine, make_session_factory, session_scope
from common.events.envelope import build_envelope
from services.billing.app import consumers as c
from services.billing.app import models as m

CONS = {"GENMED": 30000, "DERM": 50000, "CARD": 80000, "ORTHO": 60000, "PAED": 40000, "ENT": 50000, "GYN": 60000,
        "EMER": 70000}
BED = {"GENERAL": 200000, "ICU": 800000, "PAEDIATRIC": 300000, "PRIVATE": 500000}
LAB_GROUPS = {20000: ["HGB", "WBC", "PLT", "RBC", "HCT", "MCV"], 25000: ["GLU", "UREA", "CREA", "NA", "K", "CL", "ALT", "AST"],
              30000: ["CHOL", "TG", "HDL", "LDL"], 40000: ["TSH", "T3", "T4"], 35000: ["PT", "INR", "APTT"]}
PROC = {"DRESSING": 15000, "ECG": 30000, "NEBULISATION": 20000}
NS = uuid.UUID("12345678-1234-5678-1234-567812345678")


def tariff_rows() -> list[tuple[str, str, str, int]]:
    rows = [(f"CONS-{k}", f"Consultation {k}", "consultation", v) for k, v in CONS.items()]
    rows += [(f"BED-{k}", f"Bed day {k.lower()}", "stay", v) for k, v in BED.items()]
    rows += [(f"LAB-{t}", f"Lab test {t}", "lab", p) for p, ts in LAB_GROUPS.items() for t in ts]
    rows += [("LAB-GENERIC", "Lab test (other)", "lab", 25000)]
    rows += [(f"PROC-{k}", f"Procedure {k.lower()}", "procedure", v) for k, v in PROC.items()]
    return rows


def _env(name: str, etype: str, data: dict, pid: str):
    from common.pseudonym import patient_ref
    return build_envelope(etype, data, producer="seed", patient_ref=patient_ref(pid), event_id=str(uuid.uuid5(NS, name)))


def seed(session_factory=None) -> dict:
    if session_factory is None:
        eng = make_engine("billing-service")
        create_all(eng)
        session_factory = make_session_factory(eng)
    n = 0
    with session_scope(session_factory) as s:
        for code, desc, cat, price in tariff_rows():
            if s.get(m.Tariff, code) is None:
                s.add(m.Tariff(tariff_code=code, description=desc, category=cat, unit_price_minor=price,
                               updated_by_sub="seed"))
                n += 1
        s.flush()
        pid, adm = "P-CLAIMGAP", "ADM-SEEDGAP"
        if s.scalars(select(m.Invoice).where(m.Invoice.admission_id == adm)).first() is None:
            if s.get(m.PatientAccount, pid) is None:
                s.add(m.PatientAccount(patient_id=pid, payer_type="insured"))
            base = {"admission_id": adm, "patient_id": pid, "ward_id": "W-SEED", "bed_id": "B-SEED", "ward_type": "general"}
            c.on_patient_admitted(s, _env("adm", "PatientAdmitted",
                                          {**base, "admitted_at": "2026-12-10T08:00:00Z"}, pid))
            c.on_medication_dispensed(s, _env("med", "MedicationDispensed",
                                              {"dispense_id": "DSP-SEED", "prescription_id": "RX-SEED", "encounter_id": "E-SEED",
                                               "admission_id": adm, "patient_id": pid, "complete": True,
                                               "items": [{"drug_id": "DRG-PARACETAMOL", "quantity": 10, "unit_price_minor": 200}]}, pid))
            c.on_lab_result_ready(s, _env("lab", "LabResultReady",
                                          {"result_ref": "RS-SEED", "order_id": "LO-SEED", "encounter_id": "E-SEED",
                                           "admission_id": adm, "patient_id": pid, "doctor_id": "D-SEED", "tests": ["HGB", "K"],
                                           "abnormal": False, "abnormal_tests": [], "critical": False,
                                           "entered_at": "2026-12-11T08:00:00Z"}, pid))
            c.on_patient_discharged(s, _env("dis", "PatientDischarged",
                                            {**base, "admitted_at": "2026-12-10T08:00:00Z", "discharged_at": "2026-12-13T09:00:00Z",
                                             "stays": [{"ward_id": "W-SEED", "ward_type": "general",
                                                        "from": "2026-12-10T08:00:00Z", "to": "2026-12-13T09:00:00Z"}]}, pid))
    return {"tariff_created": n}


if __name__ == "__main__":
    print(seed())
