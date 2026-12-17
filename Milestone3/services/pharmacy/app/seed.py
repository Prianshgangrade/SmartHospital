"""Pharmacy seed (05 sections 4.8 / 7). Idempotent: `python -m services.pharmacy.app.seed`.

Stable fixture keys (drug_id values):
  DRUG_PARACETAMOL=DRG-PARACETAMOL  DRUG_IBUPROFEN=DRG-IBUPROFEN  DRUG_ASPIRIN=DRG-ASPIRIN  DRUG_WARFARIN=DRG-WARFARIN
  DRUG_AMOXICILLIN=DRG-AMOXICILLIN (PENICILLIN)  DRUG_CEFALEXIN=DRG-CEFALEXIN (CEPHALOSPORIN)
  DRUG_ATORVASTATIN, DRUG_CLARITHROMYCIN, DRUG_LISINOPRIL, DRUG_SPIRONOLACTONE, DRUG_METFORMIN (DRG-<NAME>)
  DRUG_LOWSTOCK=DRG-OMEPRAZOLE (on_hand=21, reorder_level=20: dispensing 1 crosses the level)
  DRUG_OUTSTOCK=DRG-SALBUTAMOL (on_hand=0)
  Interactions: WARFARIN+ASPIRIN MAJOR, WARFARIN+IBUPROFEN MAJOR, ASPIRIN+IBUPROFEN MODERATE,
  ATORVASTATIN+CLARITHROMYCIN MAJOR, LISINOPRIL+SPIRONOLACTONE MODERATE; 60 drugs total (generated ones DRG-G<nn>).
Demo prescriptions (queue): RX-FIXTURE01 (paracetamol, clean), RX-FIXTURE02 (warfarin+aspirin: MAJOR interaction),
  RX-FIXTURE03 (omepraz. qty 1), all for patient P-SEEDPHARM.
"""
from __future__ import annotations

import json
import random

from faker import Faker
from sqlalchemy import select

from common.db import create_all, make_engine, make_session_factory, session_scope
from services.pharmacy.app import models as m

SEED = 20261217

# key, name, class, allergy, min, max, daily, price, on_hand, reorder
NAMED = [
    ("PARACETAMOL", "Paracetamol 500mg", "analgesic", [], 250, 1000, 4000, 200, 500, 50),
    ("IBUPROFEN", "Ibuprofen 400mg", "analgesic", ["NSAID"], 200, 800, 2400, 300, 400, 40),
    ("ASPIRIN", "Aspirin 75mg", "cardiovascular", ["NSAID"], 75, 650, 4000, 150, 400, 40),
    ("WARFARIN", "Warfarin 5mg", "cardiovascular", [], 1, 10, 10, 500, 300, 30),
    ("AMOXICILLIN", "Amoxicillin 500mg", "antibiotic", ["PENICILLIN"], 250, 1000, 3000, 800, 300, 30),
    ("CEFALEXIN", "Cefalexin 500mg", "antibiotic", ["CEPHALOSPORIN"], 250, 1000, 4000, 900, 300, 30),
    ("ATORVASTATIN", "Atorvastatin 20mg", "cardiovascular", [], 10, 80, 80, 600, 300, 30),
    ("CLARITHROMYCIN", "Clarithromycin 500mg", "antibiotic", [], 250, 500, 1000, 1200, 200, 20),
    ("LISINOPRIL", "Lisinopril 10mg", "cardiovascular", [], 2.5, 40, 40, 400, 300, 30),
    ("SPIRONOLACTONE", "Spironolactone 25mg", "cardiovascular", [], 12.5, 100, 200, 450, 300, 30),
    ("METFORMIN", "Metformin 500mg", "antidiabetic", [], 500, 1000, 3000, 250, 500, 50),
    ("OMEPRAZOLE", "Omeprazole 20mg", "gastrointestinal", [], 10, 40, 80, 350, 21, 20),
    ("SALBUTAMOL", "Salbutamol Inhaler", "respiratory", [], 0.1, 0.2, 0.8, 1500, 0, 20),
]
PAIRS = [("WARFARIN", "ASPIRIN", "MAJOR", "kb-di-001", "WARFARIN_ASPIRIN"),
         ("WARFARIN", "IBUPROFEN", "MAJOR", "kb-di-001", "WARFARIN_IBUPROFEN"),
         ("ASPIRIN", "IBUPROFEN", "MODERATE", "kb-di-002", "ASPIRIN_IBUPROFEN"),
         ("ATORVASTATIN", "CLARITHROMYCIN", "MAJOR", "kb-di-003", "STATIN_MACROLIDE"),
         ("LISINOPRIL", "SPIRONOLACTONE", "MODERATE", "kb-di-004", "ACEI_K_SPARING")]
CLASSES = ["analgesic", "antibiotic", "cardiovascular", "antidiabetic", "gastrointestinal", "respiratory", "other"]


def seed(session_factory=None) -> dict:
    if session_factory is None:
        eng = make_engine("pharmacy-service")
        create_all(eng)
        session_factory = make_session_factory(eng)
    Faker.seed(SEED)
    fk = Faker("en_IN")
    rnd = random.Random(SEED)
    created = 0
    with session_scope(session_factory) as s:
        def add_drug(did, name, cls, allergy, mn, mx, daily, price, on_hand, reorder):
            nonlocal created
            if s.get(m.Drug, did):
                return
            s.add(m.Drug(drug_id=did, name=name, drug_class=cls, allergy_classes_json=json.dumps(allergy),
                         dose_min_mg=mn, dose_max_mg=mx, max_daily_mg=daily, unit_price_minor=price,
                         strength=name.split()[-1], dose_source_id="kb-di-007" if cls == "analgesic" else "kb-di-008"))
            s.add(m.Stock(drug_id=did, on_hand=on_hand, reorder_level=reorder))
            created += 1
        for key, name, cls, al, mn, mx, dly, price, oh, ro in NAMED:
            add_drug(f"DRG-{key}", name, cls, al, mn, mx, dly, price, oh, ro)
        for i in range(1, 60 - len(NAMED) + 1):
            add_drug(f"DRG-G{i:02d}", f"{fk.word().capitalize()} Generic {i:02d}", CLASSES[i % len(CLASSES)], [],
                     10, 500, 2000, 100 + 10 * i, rnd.randint(100, 800), rnd.randint(20, 80))
        s.flush()
        for a, b, sev, src, code in PAIRS:
            x, y = sorted((f"DRG-{a}", f"DRG-{b}"))
            if s.scalars(select(m.DrugInteraction).where(m.DrugInteraction.drug_a_id == x,
                                                         m.DrugInteraction.drug_b_id == y)).first() is None:
                s.add(m.DrugInteraction(drug_a_id=x, drug_b_id=y, severity=sev, source_id=src, code=code))
        for i in range(1, 16):  # 15 generated pairs (total 20)
            x, y = f"DRG-G{i:02d}", f"DRG-G{i + 15:02d}"
            if s.scalars(select(m.DrugInteraction).where(m.DrugInteraction.drug_a_id == x,
                                                         m.DrugInteraction.drug_b_id == y)).first() is None:
                s.add(m.DrugInteraction(drug_a_id=x, drug_b_id=y, severity=rnd.choice(["MODERATE", "MINOR"]),
                                        source_id="kb-di-005", code=f"GEN_PAIR_{i:02d}"))
        demo = [("RX-FIXTURE01", [("DRG-PARACETAMOL", 500, 3, 5, 15)]),
                ("RX-FIXTURE02", [("DRG-WARFARIN", 5, 1, 5, 5), ("DRG-ASPIRIN", 75, 1, 5, 5)]),
                ("RX-FIXTURE03", [("DRG-OMEPRAZOLE", 20, 1, 1, 1)])]
        for rid, its in demo:
            if s.get(m.PharmacyRx, rid):
                continue
            s.add(m.PharmacyRx(prescription_id=rid, patient_id="P-SEEDPHARM", doctor_id="D-SEED01",
                               encounter_id="E-SEED01", status="pending_verification",
                               warnings_json=json.dumps([{"type": "INTERACTION", "severity": "MAJOR",
                                                          "drug_id": "DRG-ASPIRIN", "other_drug_id": "DRG-WARFARIN",
                                                          "code": "WARFARIN_ASPIRIN", "source_id": "kb-di-001"}]
                                                         if rid == "RX-FIXTURE02" else [])))
            s.flush()
            for d, dose, f, days, q in its:
                s.add(m.RxItem(prescription_id=rid, drug_id=d, dose_mg=dose, frequency_per_day=f, days=days, quantity=q))
    return {"drugs_created": created}


if __name__ == "__main__":
    print(seed())
