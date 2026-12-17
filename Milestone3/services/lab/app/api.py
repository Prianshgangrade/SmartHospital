"""Lab REST endpoints lb1..lb12 (02 section 6)."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import case, select
from sqlalchemy.orm import Session

from common import auth, config, metrics
from common import logging as shlog
from common.db import get_session, new_id, utcnow
from common.errors import (
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
    ValidationAppError,
)
from common.events.outbox import add_event
from common.idempotency import idem_lookup, idem_store, require_idempotency_key
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref

from . import models as m
from . import schemas as sc
from .deps import access, audit
from .logic import direction, flag, is_critical, loads_tests, ranges_consistent, test_group, ts
from .service import alert_out, get_order, order_row_out, range_out, results_out

router = APIRouter(prefix="/v1/lab", tags=["lab"])
log = shlog.get_logger("lab")


def _parse_dt(v: str | None, name: str) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        raise ValidationAppError("bad timestamp", [{"field": name, "issue": "invalid datetime"}])


# ---- orders --------------------------------------------------------------------
@router.get("/orders")
def list_orders(request: Request, status: str | None = None, patient_id: str | None = None,
                doctor_id: str | None = None, priority: str | None = None, frm: str | None = Query(None, alias="from"),
                to: str | None = None, page: PageParams = Depends(), user=Depends(access("lab:R")),
                s: Session = Depends(get_session)):
    st = select(m.LabOrder)
    for col, v in ((m.LabOrder.status, status), (m.LabOrder.patient_id, patient_id),
                   (m.LabOrder.doctor_id, doctor_id), (m.LabOrder.priority, priority)):
        if v:
            st = st.where(col == v)
    if frm:
        st = st.where(m.LabOrder.ordered_at >= _parse_dt(frm, "from"))
    if to:
        st = st.where(m.LabOrder.ordered_at <= _parse_dt(to, "to"))
    rank = case((m.LabOrder.priority == "stat", 0), (m.LabOrder.priority == "urgent", 1), else_=2)
    res = paginate(s, st.order_by(rank, m.LabOrder.ordered_at, m.LabOrder.order_id), page, order_row_out)
    audit(s, request, user, "read", "lab_order", None, patient_id)
    s.commit()
    return res


@router.get("/orders/{order_id}")
def get_order_ep(order_id: str, request: Request, user=Depends(access("lab:R", "lab:Rrel")),
                 s: Session = Depends(get_session)):
    o = get_order(s, order_id)
    auth.patient_scope(user, o.patient_id)
    if user.role == "patient" and not o.released_to_patient:
        raise ForbiddenError("result not released")
    audit(s, request, user, "read", "lab_order", order_id, o.patient_id)
    s.commit()
    return order_row_out(o)


@router.post("/orders/{order_id}/sample")
def collect_sample(order_id: str, body: sc.SampleIn, request: Request,
                   user=Depends(access("lab:W", roles=("nurse",))), s: Session = Depends(get_session)):
    o = get_order(s, order_id)
    if o.status != "ordered":
        raise InvalidStateError("sample can only be collected for an ordered order")
    o.status, o.sample_id, o.sample_type = "sample_collected", new_id("SMP-"), body.sample_type
    o.sample_collected_at = body.collected_at.replace(tzinfo=None) if body.collected_at else utcnow()
    audit(s, request, user, "write", "lab_order", order_id, o.patient_id)
    s.commit()
    return order_row_out(o)


# ---- results -------------------------------------------------------------------
@router.post("/orders/{order_id}/results", status_code=201)
def enter_results(order_id: str, body: sc.ResultsIn, request: Request, user=Depends(access("lab:W")),
                  s: Session = Depends(get_session)):
    key = require_idempotency_key(request)
    route = f"/v1/lab/orders/{order_id}/results"
    payload = body.model_dump()
    hit = idem_lookup(s, key, user.sub, "POST", route, payload)
    if hit:
        return JSONResponse(hit[1], status_code=hit[0], headers={"Idempotent-Replay": "true"})
    o = get_order(s, order_id)
    if o.status != "sample_collected":
        raise InvalidStateError("results need a collected sample and can be entered once")
    tests = loads_tests(o.tests_json)
    given = [r.test_code for r in body.results]
    if len(set(given)) != len(given) or set(given) != set(tests):
        raise RuleViolationError("results must cover exactly the ordered tests, once each")
    ranges = {r.test_code: r for r in s.scalars(select(m.ReferenceRangeRow).where(
        m.ReferenceRangeRow.test_code.in_(tests)))}
    if set(ranges) != set(tests):
        raise RuleViolationError("unknown test code")
    now = utcnow()
    result_ref = new_id("RS-")
    o.status, o.resulted_at, o.result_ref = "resulted", now, result_ref
    o.turnaround_ms = max(0, int((now - o.ordered_at).total_seconds() * 1000))
    flags: dict[str, str] = {}
    for r in body.results:
        rg = ranges[r.test_code]
        f = flag(r.value, rg.ref_low, rg.ref_high, rg.critical_low, rg.critical_high)
        flags[r.test_code] = f
        s.add(m.LabResult(order_id=order_id, test_code=r.test_code, value=r.value, unit=rg.unit, flag=f))
    abnormal = [t for t in tests if flags[t] != "normal"]
    critical = [t for t in tests if is_critical(flags[t])]
    ts_now = ts(now)
    add_event(s, "LabResultReady", {
        "result_ref": result_ref, "order_id": order_id, "encounter_id": o.encounter_id, "patient_id": o.patient_id,
        "doctor_id": o.doctor_id, "tests": tests, "abnormal": bool(abnormal), "abnormal_tests": abnormal,
        "critical": bool(critical), "entered_at": ts_now}, patient_id=o.patient_id,
        occurred_at=now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
    alerts = []
    for t in critical:
        a = m.CriticalAlert(alert_id=new_id("CA-"), order_id=order_id, patient_id=o.patient_id,
                            doctor_id=o.doctor_id, test_code=t, flag=flags[t], detected_at=now, status="sent")
        s.add(a)
        alerts.append(a)
        add_event(s, "CriticalLabValueDetected", {
            "alert_id": a.alert_id, "order_id": order_id, "result_ref": result_ref, "encounter_id": o.encounter_id,
            "patient_id": o.patient_id, "doctor_id": o.doctor_id, "test_code": t, "direction": direction(flags[t]),
            "detected_at": ts_now}, patient_id=o.patient_id, occurred_at=now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"))
    audit(s, request, user, "write", "lab_result", order_id, o.patient_id)
    s.flush()
    out = results_out(s, o)
    idem_store(s, key, user.sub, "POST", route, payload, 201, out)
    s.commit()
    metrics.observe("sh.lab.turnaround_ms", o.turnaround_ms, test_group=test_group(tests))
    for a in alerts:
        metrics.add("sh.lab.critical_alerts", 1, status="sent")
        log.warning("critical_alert.detected", alert_id=a.alert_id, order_id=order_id,
                    patient_ref=patient_ref(o.patient_id), status="sent")
    return out


@router.get("/orders/{order_id}/results")
def get_results(order_id: str, request: Request, user=Depends(access("lab:R", "lab:Rrel", scope="lab:results:read")),
                s: Session = Depends(get_session)):
    o = get_order(s, order_id)
    auth.patient_scope(user, o.patient_id)
    if user.role == "patient" and not o.released_to_patient:
        raise ForbiddenError("result not released")
    if o.status != "resulted":
        raise InvalidStateError("order has no results yet")
    out = results_out(s, o)
    audit(s, request, user, "read", "lab_result", order_id, o.patient_id)
    s.commit()
    return out


@router.post("/orders/{order_id}/explanation-draft", status_code=201)
def save_draft(order_id: str, body: sc.DraftIn, request: Request,
               user=Depends(access("lab:ack", scope="lab:draft:write")), s: Session = Depends(get_session)):
    o = get_order(s, order_id)
    if o.status != "resulted":
        raise InvalidStateError("order is not resulted")
    o.draft_text = body.text
    o.draft_sources_json = json.dumps([x.model_dump() for x in body.sources])
    o.draft_created_at = utcnow()
    audit(s, request, user, "write", "lab_explanation_draft", order_id, o.patient_id)
    s.commit()
    return {"order_id": order_id, "status": "draft", "ai_generated": True, "created_at": ts(o.draft_created_at)}


@router.post("/orders/{order_id}/release")
def release(order_id: str, request: Request, body: sc.ReleaseIn | None = None, user=Depends(access("lab:ack")),
            s: Session = Depends(get_session)):
    o = get_order(s, order_id)
    if o.status != "resulted" or o.released_to_patient:
        raise InvalidStateError("order is not resulted or already released")
    text = (body.explanation_text if body else None) or o.draft_text
    if not text:
        raise RuleViolationError("explanation text required when no draft exists")
    o.explanation_text, o.released_to_patient = text, True
    o.released_at, o.released_by_sub = utcnow(), user.sub
    audit(s, request, user, "write", "lab_release", order_id, o.patient_id)
    s.flush()
    out = results_out(s, o)
    s.commit()
    return out


# ---- reference ranges ----------------------------------------------------------
@router.get("/reference-ranges")
def list_ranges(q: str | None = None, page: PageParams = Depends(),
                user=Depends(access("lab:R", "catalog:R", scope="lab:ref:read")), s: Session = Depends(get_session)):
    st = select(m.ReferenceRangeRow)
    if q:
        like = f"%{q.lower()}%"
        st = st.where(m.ReferenceRangeRow.test_code.ilike(like) | m.ReferenceRangeRow.name.ilike(like))
    return paginate(s, st.order_by(m.ReferenceRangeRow.test_code), page, range_out)


@router.get("/reference-ranges/{test_code}")
def get_range(test_code: str, user=Depends(access("lab:R", "catalog:R", scope="lab:ref:read")),
              s: Session = Depends(get_session)):
    r = s.get(m.ReferenceRangeRow, test_code)
    if r is None:
        raise NotFoundError("test code not found")
    return range_out(r)


@router.put("/reference-ranges/{test_code}")
def update_range(test_code: str, body: sc.RangeIn, request: Request, user=Depends(access("lab:W")),
                 s: Session = Depends(get_session)):
    r = s.get(m.ReferenceRangeRow, test_code)
    if r is None:
        raise NotFoundError("test code not found")
    vals = {k: getattr(r, k) for k in ("ref_low", "ref_high", "critical_low", "critical_high")}
    for k in body.model_fields_set:
        vals[k] = getattr(body, k)
    if any(v is not None and not math.isfinite(v) for v in vals.values()) or not ranges_consistent(
            vals["critical_low"], vals["ref_low"], vals["ref_high"], vals["critical_high"]):
        raise RuleViolationError("require critical_low <= ref_low <= ref_high <= critical_high")
    for k, v in vals.items():
        setattr(r, k, v)
    r.updated_at = utcnow()
    audit(s, request, user, "write", "reference_range", test_code, None)
    s.commit()
    return range_out(r)


# ---- critical alerts -----------------------------------------------------------
@router.get("/critical-alerts")
def list_alerts(request: Request, status: str | None = None, doctor_id: str | None = None,
                frm: str | None = Query(None, alias="from"), page: PageParams = Depends(),
                user=Depends(access(roles=("doctor", "lab_technician", "administrator"))),
                s: Session = Depends(get_session)):
    st = select(m.CriticalAlert)
    if user.role == "doctor":
        st = st.where(m.CriticalAlert.doctor_id == (user.doctor_id or "__none__"))
    elif doctor_id:
        st = st.where(m.CriticalAlert.doctor_id == doctor_id)
    if status:
        st = st.where(m.CriticalAlert.status == status)
    if frm:
        st = st.where(m.CriticalAlert.detected_at >= _parse_dt(frm, "from"))
    res = paginate(s, st.order_by(m.CriticalAlert.detected_at.desc(), m.CriticalAlert.alert_id), page, alert_out)
    audit(s, request, user, "read", "critical_alert", None, None)
    s.commit()
    return res


@router.post("/critical-alerts/{alert_id}/ack")
def ack_alert(alert_id: str, request: Request, user=Depends(access("lab:ack")), s: Session = Depends(get_session)):
    a = s.get(m.CriticalAlert, alert_id)
    if a is None:
        raise NotFoundError("alert not found")
    if a.status == "acknowledged":
        return alert_out(a)
    now = utcnow()
    target = timedelta(minutes=config.get_int("CRITICAL_ACK_TARGET_MIN", 10))
    a.acknowledged_late = a.status == "late" or (now - a.detected_at) > target
    a.status, a.acknowledged_at = "acknowledged", now
    a.acknowledged_by_sub, a.acknowledged_by_role = user.sub, user.role
    a.ack_seconds = int((now - a.detected_at).total_seconds())
    audit(s, request, user, "write", "critical_alert", alert_id, a.patient_id)
    s.commit()
    metrics.add("sh.lab.critical_alerts", 1, status="acknowledged")
    metrics.observe("sh.lab.critical_ack_ms", max(0, (now - a.detected_at).total_seconds() * 1000))
    return alert_out(a)
