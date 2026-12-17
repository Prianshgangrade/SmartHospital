"""Lab serializers + DB helpers."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from common.errors import NotFoundError

from . import models as m
from .catalogue import CATALOGUE
from .logic import loads_tests, ts


def order_row_out(o: m.LabOrder) -> dict:
    return {"order_id": o.order_id, "patient_id": o.patient_id, "encounter_id": o.encounter_id,
            "doctor_id": o.doctor_id, "tests": loads_tests(o.tests_json), "priority": o.priority,
            "status": o.status, "sample_id": o.sample_id, "sample_type": o.sample_type,
            "sample_collected_at": ts(o.sample_collected_at), "resulted_at": ts(o.resulted_at),
            "released_to_patient": bool(o.released_to_patient), "released_at": ts(o.released_at),
            "ordered_at": ts(o.ordered_at)}


def range_out(r: m.ReferenceRangeRow) -> dict:
    return {"test_code": r.test_code, "name": r.name, "unit": r.unit, "specimen": r.specimen,
            "ref_low": r.ref_low, "ref_high": r.ref_high, "critical_low": r.critical_low,
            "critical_high": r.critical_high, "updated_at": ts(r.updated_at)}


def alert_out(a: m.CriticalAlert) -> dict:
    return {"alert_id": a.alert_id, "order_id": a.order_id, "patient_id": a.patient_id, "doctor_id": a.doctor_id,
            "test_code": a.test_code, "flag": a.flag, "detected_at": ts(a.detected_at), "status": a.status,
            "acknowledged_at": ts(a.acknowledged_at), "acknowledged_by_sub": a.acknowledged_by_sub,
            "acknowledged_by_role": a.acknowledged_by_role, "ack_seconds": a.ack_seconds}


def results_out(s: Session, o: m.LabOrder) -> dict:
    lines = []
    rows = {r.test_code: r for r in s.scalars(select(m.LabResult).where(m.LabResult.order_id == o.order_id))}
    ranges = {r.test_code: r for r in s.scalars(select(m.ReferenceRangeRow).where(
        m.ReferenceRangeRow.test_code.in_(list(rows) or [""])))}
    for code in loads_tests(o.tests_json):
        r = rows.get(code)
        if r is None:
            continue
        rg = ranges.get(code)
        lines.append({"test_code": code, "name": rg.name if rg else code, "value": r.value, "unit": r.unit,
                      "ref_low": rg.ref_low if rg else None, "ref_high": rg.ref_high if rg else None,
                      "critical_low": rg.critical_low if rg else None,
                      "critical_high": rg.critical_high if rg else None, "flag": r.flag,
                      "abnormal": r.flag != "normal"})
    alerts = s.scalars(select(m.CriticalAlert.alert_id).where(m.CriticalAlert.order_id == o.order_id)
                       .order_by(m.CriticalAlert.detected_at, m.CriticalAlert.alert_id)).all()
    return {"order_id": o.order_id, "patient_id": o.patient_id, "doctor_id": o.doctor_id, "status": o.status,
            "resulted_at": ts(o.resulted_at), "turnaround_ms": o.turnaround_ms, "results": lines,
            "released_to_patient": bool(o.released_to_patient), "released_at": ts(o.released_at),
            "released_by_sub": o.released_by_sub,
            "explanation_text": o.explanation_text if o.released_to_patient else o.draft_text,
            "critical_alert_ids": list(alerts)}


def get_order(s: Session, order_id: str) -> m.LabOrder:
    o = s.get(m.LabOrder, order_id)
    if o is None:
        raise NotFoundError("lab order not found")
    return o


def seed_ranges(s: Session) -> int:
    n = 0
    for code, name, group, unit, lo, hi, cl, ch in CATALOGUE:
        if s.get(m.ReferenceRangeRow, code) is None:
            s.add(m.ReferenceRangeRow(test_code=code, name=name, test_group=group, unit=unit, specimen="blood",
                                      ref_low=lo, ref_high=hi, critical_low=cl, critical_high=ch))
            n += 1
    return n
