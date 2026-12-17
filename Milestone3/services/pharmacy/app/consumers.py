"""pharmacy-service consumer: PrescriptionIssued -> verification queue entry (create-if-absent)."""
from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from common.db import add_failed_work, utcnow
from common.events.consumer import BaseConsumer
from services.pharmacy.app import logic
from services.pharmacy.app.models import Drug, DrugInteraction, PharmacyRx, RxItem, Stock

SUBSCRIPTION = "pharmacy-service"


def _parse(ts: str | None):
    try:
        return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return utcnow()


def on_prescription_issued(session: Session, env: dict) -> None:
    d = env["data"]
    pid = d["prescription_id"]
    if session.get(PharmacyRx, pid) is not None:
        return
    items = d["items"]
    drugs = {x.drug_id: x for x in session.scalars(select(Drug).where(Drug.drug_id.in_([i["drug_id"] for i in items])))}
    unknown = [i["drug_id"] for i in items if i["drug_id"] not in drugs]
    if unknown:  # permanent data problem: keep the prescription out of the queue, record failed_work
        add_failed_work(session, "event", env["event_id"], "NOT_FOUND", f"unknown drug {unknown[0]}", json.dumps(env))
        return
    dm = {k: {"allergy_classes": json.loads(v.allergy_classes_json), "dose_min_mg": v.dose_min_mg,
              "dose_max_mg": v.dose_max_mg, "max_daily_mg": v.max_daily_mg, "dose_source_id": v.dose_source_id}
          for k, v in drugs.items()}
    inter = [{"a": x.drug_a_id, "b": x.drug_b_id, "severity": x.severity, "source_id": x.source_id, "code": x.code}
             for x in session.scalars(select(DrugInteraction))]
    on_hand = {s.drug_id: s.on_hand for s in session.scalars(select(Stock).where(Stock.drug_id.in_(list(drugs))))}
    warns = logic.compute_warnings(items, dm, inter, on_hand, d.get("allergy_classes"),
                                   d.get("current_medication_drug_ids"))
    session.add(PharmacyRx(prescription_id=pid, patient_id=d["patient_id"], doctor_id=d.get("doctor_id"),
                           encounter_id=d.get("encounter_id"), status="pending_verification",
                           warnings_json=json.dumps(warns), issued_at=_parse(env.get("occurred_at"))))
    session.flush()
    for it in items:
        session.add(RxItem(prescription_id=pid, drug_id=it["drug_id"], dose_mg=it["dose_mg"],
                           frequency_per_day=it["frequency_per_day"], days=it["days"], quantity=it["quantity"]))


def make_consumer() -> BaseConsumer:
    return BaseConsumer(SUBSCRIPTION, {"PrescriptionIssued": on_prescription_issued})
