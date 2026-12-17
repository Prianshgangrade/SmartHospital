"""EMR event consumers (subscription 'emr-service'; idempotent via BaseConsumer + create-if-absent)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from common import config
from common import logging as shlog
from common.db import new_id, utcnow
from common.events.consumer import BaseConsumer
from common.http import ServiceClient

from . import models as m
from .logic import dumps

log = shlog.get_logger("emr.consumer")
_lab: dict = {"client": None}


def fetch_lab_results(order_id: str) -> dict:
    """R5: GET lab results with a service token (scope lab:results:read). Tests monkeypatch this function."""
    if _lab["client"] is None:
        _lab["client"] = ServiceClient(config.get("LAB_URL", "http://localhost:8106"), name="lab-service",
                                       scopes=["lab:results:read"])
    return _lab["client"].get(f"/v1/lab/orders/{order_id}/results")


def _parse(ts: str | None) -> datetime:
    if not ts:
        return utcnow()
    return datetime.strptime(ts.replace("Z", "")[:19], "%Y-%m-%dT%H:%M:%S")


def on_checked_in(s: Session, env: dict) -> None:
    d = env["data"]
    if s.scalars(select(m.Encounter).where(m.Encounter.appointment_id == d["appointment_id"])).first():
        return
    s.add(m.Encounter(encounter_id=new_id("E-"), patient_id=d["patient_id"], doctor_id=d.get("doctor_id"),
                      appointment_id=d["appointment_id"], type="opd", status="open",
                      opened_at=_parse(d.get("checked_in_at"))))


def _link(s: Session, d: dict, status: str) -> m.AdmissionLink:
    link = s.get(m.AdmissionLink, d["admission_id"])
    if link is None:
        link = m.AdmissionLink(admission_id=d["admission_id"], patient_id=d["patient_id"], status=status)
        s.add(link)
        s.flush()
    return link


def on_admitted(s: Session, env: dict) -> None:
    d = env["data"]
    existing = s.get(m.AdmissionLink, d["admission_id"])
    if existing is not None:  # tombstone from a late event ordering: do not reopen
        if existing.status in ("cancelled", "discharged"):
            return
    else:
        _link(s, d, "admitted")
    if s.scalars(select(m.Encounter).where(m.Encounter.admission_id == d["admission_id"],
                                           m.Encounter.type == "ipd")).first():
        return
    s.add(m.Encounter(encounter_id=new_id("E-"), patient_id=d["patient_id"], doctor_id=d.get("admitting_doctor_id"),
                      admission_id=d["admission_id"], type="ipd", status="open", opened_at=_parse(d.get("admitted_at"))))


def on_cancelled(s: Session, env: dict) -> None:
    d = env["data"]
    link = _link(s, d, "cancelled")
    link.status = "cancelled"
    for e in s.scalars(select(m.Encounter).where(m.Encounter.admission_id == d["admission_id"],
                                                 m.Encounter.type == "ipd", m.Encounter.status == "open")):
        e.status, e.closed_at = "cancelled", utcnow()


def on_discharged(s: Session, env: dict) -> None:
    d = env["data"]
    link = _link(s, d, "discharged")
    if link.status != "cancelled":
        link.status, link.discharged_at = "discharged", _parse(d.get("discharged_at"))


def on_result_ready(s: Session, env: dict) -> None:
    d = env["data"]
    res = fetch_lab_results(d["order_id"])
    row = s.get(m.ResultCopy, d["result_ref"])
    vals = dumps([{k: r.get(k) for k in ("test_code", "value", "unit", "ref_low", "ref_high", "flag")}
                  for r in res.get("results", [])])
    when = _parse(res.get("resulted_at") or d.get("entered_at"))
    if row is None:
        s.add(m.ResultCopy(result_ref=d["result_ref"], order_id=d["order_id"], encounter_id=d["encounter_id"],
                           patient_id=d["patient_id"], results_json=vals, abnormal=bool(d.get("abnormal")),
                           resulted_at=when))
    else:
        row.results_json, row.abnormal, row.resulted_at = vals, bool(d.get("abnormal")), when
    o = s.get(m.LabOrderRow, d["order_id"])
    if o is not None:
        o.status = "resulted"


def on_dispensed(s: Session, env: dict) -> None:
    d = env["data"]
    rx = s.get(m.PrescriptionRow, d["prescription_id"])
    if rx is not None and d.get("complete"):
        rx.status = "dispensed"


def make_consumer() -> BaseConsumer:
    return BaseConsumer("emr-service", {
        "PatientCheckedIn": on_checked_in, "PatientAdmitted": on_admitted, "AdmissionCancelled": on_cancelled,
        "PatientDischarged": on_discharged, "LabResultReady": on_result_ready, "MedicationDispensed": on_dispensed})
