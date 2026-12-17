"""billing-service consumers (01 5.3, 03). One subscription `billing-service` across topics; all idempotent."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from common.db import new_id
from common.errors import EventSchemaError
from common.events.consumer import BaseConsumer
from services.billing.app import invoicing, logic
from services.billing.app.models import AdmissionState, Charge, Invoice, PatientAccount, Tariff

SUBSCRIPTION = "billing-service"


def _ts(v: str | None) -> datetime | None:
    if not v:
        return None
    return datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")


def _admission_void(session: Session, admission_id: str | None) -> bool:
    if not admission_id:
        return False
    st = session.get(AdmissionState, admission_id)
    return bool(st and st.status == "void")


def add_event_charge(session: Session, env: dict, *, patient_id: str, tariff_code: str, quantity: int,
                     line_key: str, encounter_id: str | None, admission_id: str | None,
                     unit_price_minor: int | None = None, description: str | None = None) -> Charge | None:
    """Idempotent on (source_event_id, line_key)."""
    eid = env["event_id"]
    if session.scalars(select(Charge).where(Charge.source_event_id == eid, Charge.line_key == line_key)).first():
        return None
    tariff = session.get(Tariff, tariff_code)
    price = unit_price_minor if unit_price_minor is not None else (tariff.unit_price_minor if tariff else 0)
    ch = Charge(charge_id=new_id("CH-"), patient_id=patient_id, encounter_id=encounter_id, admission_id=admission_id,
                tariff_code=tariff_code, description=description or (tariff.description if tariff else tariff_code),
                category=logic.category_for(tariff_code), quantity=quantity, unit_price_minor=price,
                amount_minor=logic.line_total(quantity, price),
                status="void" if _admission_void(session, admission_id) else "pending",
                source="event", source_event_id=eid, line_key=line_key)
    session.add(ch)
    session.flush()
    return ch


def on_patient_registered(session: Session, env: dict) -> None:
    d = env["data"]
    if session.get(PatientAccount, d["patient_id"]) is None:
        session.add(PatientAccount(patient_id=d["patient_id"], payer_type=d.get("payer_type", "self")))


def on_encounter_closed(session: Session, env: dict) -> None:
    d = env["data"]
    for s in d.get("services", []):
        code = s["service_code"]
        add_event_charge(session, env, patient_id=d["patient_id"], tariff_code=code, quantity=s["quantity"],
                         line_key=code, encounter_id=d["encounter_id"], admission_id=d.get("admission_id"))


def on_lab_result_ready(session: Session, env: dict) -> None:
    d = env["data"]
    for t in d["tests"]:
        code = f"LAB-{t}" if session.get(Tariff, f"LAB-{t}") else "LAB-GENERIC"
        add_event_charge(session, env, patient_id=d["patient_id"], tariff_code=code, quantity=1, line_key=t,
                         encounter_id=d.get("encounter_id"), admission_id=d.get("admission_id"),
                         description=f"Lab test {t}")


def on_medication_dispensed(session: Session, env: dict) -> None:
    d = env["data"]
    for it in d["items"]:
        add_event_charge(session, env, patient_id=d["patient_id"], tariff_code=it["drug_id"], quantity=it["quantity"],
                         line_key=it["drug_id"], encounter_id=d.get("encounter_id"), admission_id=d.get("admission_id"),
                         unit_price_minor=it.get("unit_price_minor"), description=f"Medication {it['drug_id']}")


def _ledger(session: Session, d: dict) -> AdmissionState:
    st = session.get(AdmissionState, d["admission_id"])
    if st is None:
        st = AdmissionState(admission_id=d["admission_id"], patient_id=d["patient_id"], status="open",
                            admitted_at=_ts(d.get("admitted_at")), ward_type=d.get("ward_type"))
        session.add(st)
        session.flush()
    return st


def on_patient_admitted(session: Session, env: dict) -> None:
    _ledger(session, env["data"])  # create-if-absent; a void/closed ledger is not reopened


def on_admission_cancelled(session: Session, env: dict) -> None:
    d = env["data"]
    st = _ledger(session, d)
    st.status = "void"
    for ch in session.scalars(select(Charge).where(Charge.admission_id == d["admission_id"],
                                                   Charge.status == "pending")):
        ch.status, ch.void_reason = "void", "admission cancelled"


def on_patient_discharged(session: Session, env: dict) -> None:
    d = env["data"]
    adm, dis = _ts(d["admitted_at"]), _ts(d["discharged_at"])
    if dis < adm:
        raise EventSchemaError("discharged_at before admitted_at")
    st = _ledger(session, d)
    if st.status == "void":
        return
    st.admitted_at, st.discharged_at, st.ward_type = adm, dis, d.get("ward_type")
    stays = d.get("stays") or [{"ward_type": d.get("ward_type"), "from": d["admitted_at"], "to": d["discharged_at"]}]
    for i, sg in enumerate(stays):
        wt = (sg.get("ward_type") or "general").upper()
        code = f"BED-{wt}" if session.get(Tariff, f"BED-{wt}") else "BED-GENERAL"
        days = logic.stay_days(_ts(sg["from"]), _ts(sg["to"]))
        add_event_charge(session, env, patient_id=d["patient_id"], tariff_code=code, quantity=days,
                         line_key=f"bed_day:{i}", encounter_id=None, admission_id=d["admission_id"],
                         description=f"Ward stay {wt.lower()}")
    st.status = "closed"
    exists = session.scalars(select(Invoice).where(Invoice.admission_id == d["admission_id"],
                                                   Invoice.origin == "AUTO")).first()
    if exists is None:
        charges = invoicing.pending_charges(session, d["patient_id"], "ipd", None, d["admission_id"])
        if charges:
            invoicing.generate_invoice(session, patient_id=d["patient_id"], inv_type="ipd", encounter_id=None,
                                       admission_id=d["admission_id"], issued_by="svc:billing-service",
                                       charges=charges)


HANDLERS = {"PatientRegistered": on_patient_registered, "EncounterClosed": on_encounter_closed,
            "LabResultReady": on_lab_result_ready, "MedicationDispensed": on_medication_dispensed,
            "PatientAdmitted": on_patient_admitted, "PatientDischarged": on_patient_discharged,
            "AdmissionCancelled": on_admission_cancelled}


def make_consumer() -> BaseConsumer:
    return BaseConsumer(SUBSCRIPTION, dict(HANDLERS))
