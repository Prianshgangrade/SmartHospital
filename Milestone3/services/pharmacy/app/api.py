"""Pharmacy REST endpoints ph1-ph11 (02 section 7)."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from common import logging as shlog
from common import metrics
from common.audit import write_audit
from common.auth import User
from common.db import get_session, new_id, utcnow
from common.errors import (
    InsufficientStockError,
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
)
from common.events.outbox import add_event
from common.idempotency import idem_lookup, idem_store, require_idempotency_key
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref as make_ref
from services.pharmacy.app import logic
from services.pharmacy.app.deps import access, iso
from services.pharmacy.app.models import (
    Dispense,
    DispenseItem,
    Drug,
    PharmacyRx,
    RxItem,
    Stock,
    StockMovement,
)
from services.pharmacy.app.schemas import DispenseIn, ReceiveIn, ReorderIn, VerifyIn

router = APIRouter()
log = shlog.get_logger("pharmacy")

READ_RX = access(("pharmacist", "doctor", "nurse"), ("pharmacy:rx:read", "pharmacy:queue:read"))
READ_ROLES = access(("pharmacist", "doctor", "nurse"))
PH_ONLY = access(("pharmacist",))
CATALOG = access(("doctor", "nurse", "pharmacist", "administrator"))
STOCK_LIST = access(("pharmacist", "nurse", "doctor", "administrator"), ("pharmacy:stock:read", "ops:read"))
STOCK_ONE = access(("pharmacist", "nurse", "doctor", "administrator"), ("pharmacy:stock:read",))


# ---- serializers -----------------------------------------------------------
def drug_out(d: Drug) -> dict:
    return {"drug_id": d.drug_id, "name": d.name, "form": d.form, "strength": d.strength, "drug_class": d.drug_class,
            "dose_min_mg": d.dose_min_mg, "dose_max_mg": d.dose_max_mg, "max_daily_mg": d.max_daily_mg,
            "active": d.active}


def stock_out(s: Stock, drug: Drug | None, requested: int | None = None) -> dict:
    o = {"drug_id": s.drug_id, "name": drug.name if drug else None, "unit": drug.unit if drug else "unit",
         "on_hand": s.on_hand, "reorder_level": s.reorder_level, "below_reorder": s.on_hand <= s.reorder_level,
         "updated_at": iso(s.updated_at)}
    if requested is not None:
        o["requested"] = requested
        o["sufficient"] = s.on_hand >= requested
    return o


def rx_out(session: Session, rx: PharmacyRx) -> dict:
    lines = session.scalars(select(RxItem).where(RxItem.prescription_id == rx.prescription_id).order_by(RxItem.id)).all()
    items = []
    for ln in lines:
        d = session.get(Drug, ln.drug_id)
        st = session.get(Stock, ln.drug_id)
        items.append({"drug_id": ln.drug_id, "drug_name": d.name if d else None, "drug_class": d.drug_class if d else None,
                      "dose_mg": ln.dose_mg, "dose_min_mg": d.dose_min_mg if d else None,
                      "dose_max_mg": d.dose_max_mg if d else None, "frequency_per_day": ln.frequency_per_day,
                      "days": ln.days, "quantity": ln.quantity, "on_hand": st.on_hand if st else 0})
    ver = None
    if rx.decision:
        ver = {"decision": rx.decision, "reason": rx.reason, "warning_refs": json.loads(rx.warning_refs_json),
               "decided_by_sub": rx.decided_by_sub, "decided_by_role": rx.decided_by_role, "via": rx.via,
               "decided_at": iso(rx.decided_at)}
    return {"prescription_id": rx.prescription_id, "patient_id": rx.patient_id, "doctor_id": rx.doctor_id,
            "encounter_id": rx.encounter_id, "status": rx.status, "items": items, "verification": ver,
            "warnings": json.loads(rx.warnings_json), "issued_at": iso(rx.issued_at),
            "received_at": iso(rx.received_at)}


def dispense_out(session: Session, d: Dispense) -> dict:
    items = session.scalars(select(DispenseItem).where(DispenseItem.dispense_id == d.dispense_id)
                            .order_by(DispenseItem.id)).all()
    return {"dispense_id": d.dispense_id, "prescription_id": d.prescription_id, "patient_id": d.patient_id,
            "items": [{"drug_id": i.drug_id, "quantity": i.quantity} for i in items],
            "dispensed_by_sub": d.dispensed_by_sub, "dispensed_at": iso(d.dispensed_at)}


def _audit(session, user, action, rtype, rid, pid=None):
    write_audit(session, user, action, (rtype, rid), purpose="dispensing", patient_ref=make_ref(pid) if pid else None)


def _get_rx(session: Session, pid: str) -> PharmacyRx:
    rx = session.get(PharmacyRx, pid)
    if rx is None:
        raise NotFoundError("prescription not found")
    return rx


# ---- queue -----------------------------------------------------------------
@router.get("/v1/pharmacy/queue", tags=["pharmacy"])
def queue(status: str = Query("pending_verification"), patient_id: str | None = None, pp: PageParams = Depends(),
          user: User = Depends(READ_ROLES), session: Session = Depends(get_session)):
    stmt = select(PharmacyRx).where(PharmacyRx.status == status)
    if patient_id:
        stmt = stmt.where(PharmacyRx.patient_id == patient_id)
    stmt = stmt.order_by(PharmacyRx.received_at, PharmacyRx.prescription_id)
    res = paginate(session, stmt, pp, lambda r: rx_out(session, r))
    _audit(session, user, "read", "prescription_queue", None, patient_id)
    session.commit()
    return res


@router.get("/v1/pharmacy/prescriptions/{prescription_id}", tags=["pharmacy"])
def get_prescription(prescription_id: str, user: User = Depends(READ_RX), session: Session = Depends(get_session)):
    rx = _get_rx(session, prescription_id)
    _audit(session, user, "read", "prescription", rx.prescription_id, rx.patient_id)
    session.commit()
    return rx_out(session, rx)


@router.post("/v1/pharmacy/queue/{prescription_id}/verify", tags=["pharmacy"])
def verify(prescription_id: str, body: VerifyIn, request: Request, user: User = Depends(PH_ONLY),
           session: Session = Depends(get_session)):
    rx = _get_rx(session, prescription_id)
    if rx.status != "pending_verification":
        raise InvalidStateError("prescription is not pending verification")
    warnings = json.loads(rx.warnings_json)
    err = logic.check_decision(body.decision, body.reason, warnings)
    if err:
        raise RuleViolationError(err, [{"field": "reason" if "reason" in err else "decision", "issue": err}])
    rx.status = "rejected" if body.decision == "reject" else "verified"
    rx.decision, rx.reason = body.decision, body.reason
    rx.warning_refs_json = json.dumps(body.warning_refs)
    rx.decided_by_sub, rx.decided_by_role = user.sub, user.role
    rx.via = request.headers.get("x-via-agent") or request.headers.get("x-agent-name")
    rx.decided_at = utcnow()
    _audit(session, user, "write", "prescription", rx.prescription_id, rx.patient_id)
    session.commit()
    log.info("pharmacy.verified", status=rx.status, operation="verify")
    return rx_out(session, rx)


# ---- dispense --------------------------------------------------------------
@router.post("/v1/dispense", status_code=201, tags=["pharmacy"])
def dispense(body: DispenseIn, request: Request, user: User = Depends(PH_ONLY), session: Session = Depends(get_session)):
    key = require_idempotency_key(request)
    payload = body.model_dump()
    hit = idem_lookup(session, key, user.sub, "POST", "/v1/dispense", payload)
    if hit:
        return JSONResponse(hit[1], status_code=hit[0], headers={"Idempotent-Replay": "true"})
    rx = _get_rx(session, body.prescription_id)
    if rx.status != "verified":
        raise InvalidStateError("prescription is not verified")
    lines = session.scalars(select(RxItem).where(RxItem.prescription_id == rx.prescription_id)
                            .order_by(RxItem.id)).all()
    need: dict[str, int] = {}
    for ln in lines:
        need[ln.drug_id] = need.get(ln.drug_id, 0) + ln.quantity
    stocks = {}
    for did, q in need.items():
        st = session.get(Stock, did)
        if st is None or st.on_hand < q:
            raise InsufficientStockError("insufficient stock", [{"field": "items", "issue": did}])
        stocks[did] = st
    dsp = Dispense(dispense_id=new_id("DSP-"), prescription_id=rx.prescription_id, patient_id=rx.patient_id,
                   dispensed_by_sub=user.sub)
    session.add(dsp)
    session.flush()
    items_ev = []
    for did, q in need.items():
        st = stocks[did]
        before = st.on_hand
        st.on_hand = before - q
        st.updated_at = utcnow()
        session.add(DispenseItem(dispense_id=dsp.dispense_id, drug_id=did, quantity=q))
        session.add(StockMovement(drug_id=did, delta=-q, reason="dispense", ref=dsp.dispense_id))
        d = session.get(Drug, did)
        items_ev.append({"drug_id": did, "quantity": q, "unit_price_minor": d.unit_price_minor if d else 0})
        if logic.crossed_reorder(before, st.on_hand, st.reorder_level):
            cat = (d.drug_class if d else "other")
            add_event(session, "StockBelowReorderLevel",
                      {"drug_id": did, "category": cat, "current_stock": st.on_hand, "reorder_level": st.reorder_level},
                      patient_ref=None)
            metrics.add("sh.pharmacy.stock_low", 1, category=cat)
    rx.status = "dispensed"
    add_event(session, "MedicationDispensed",
              {"dispense_id": dsp.dispense_id, "prescription_id": rx.prescription_id, "encounter_id": rx.encounter_id,
               "patient_id": rx.patient_id, "items": items_ev, "complete": True}, patient_id=rx.patient_id)
    _audit(session, user, "write", "dispense", dsp.dispense_id, rx.patient_id)
    out = dispense_out(session, dsp)
    idem_store(session, key, user.sub, "POST", "/v1/dispense", payload, 201, out)
    session.commit()
    return out


@router.get("/v1/dispense/{dispense_id}", tags=["pharmacy"])
def get_dispense(dispense_id: str, user: User = Depends(READ_ROLES), session: Session = Depends(get_session)):
    d = session.get(Dispense, dispense_id)
    if d is None:
        raise NotFoundError("dispense not found")
    _audit(session, user, "read", "dispense", d.dispense_id, d.patient_id)
    session.commit()
    return dispense_out(session, d)


# ---- drugs -----------------------------------------------------------------
@router.get("/v1/drugs", tags=["catalog"])
def list_drugs(q: str | None = None, drug_class: str | None = None, pp: PageParams = Depends(),
               user: User = Depends(CATALOG), session: Session = Depends(get_session)):
    stmt = select(Drug)
    if q:
        stmt = stmt.where(Drug.name.ilike(f"%{q}%"))
    if drug_class:
        stmt = stmt.where(Drug.drug_class == drug_class)
    return paginate(session, stmt.order_by(Drug.drug_id), pp, drug_out)


@router.get("/v1/drugs/{drug_id}", tags=["catalog"])
def get_drug(drug_id: str, user: User = Depends(CATALOG), session: Session = Depends(get_session)):
    d = session.get(Drug, drug_id)
    if d is None:
        raise NotFoundError("drug not found")
    return drug_out(d)


# ---- stock -----------------------------------------------------------------
@router.get("/v1/stock", tags=["stock"])
def list_stock(below_reorder: bool | None = None, q: str | None = None, pp: PageParams = Depends(),
               user: User = Depends(STOCK_LIST), session: Session = Depends(get_session)):
    stmt = select(Stock).join(Drug, Drug.drug_id == Stock.drug_id)
    if below_reorder is True:
        stmt = stmt.where(Stock.on_hand <= Stock.reorder_level)
    elif below_reorder is False:
        stmt = stmt.where(Stock.on_hand > Stock.reorder_level)
    if q:
        stmt = stmt.where(Drug.name.ilike(f"%{q}%"))
    return paginate(session, stmt.order_by(Stock.drug_id), pp, lambda s: stock_out(s, session.get(Drug, s.drug_id)))


def _stock(session: Session, drug_id: str) -> Stock:
    s = session.get(Stock, drug_id)
    if s is None:
        raise NotFoundError("drug not found")
    return s


@router.get("/v1/stock/{drug_id}", tags=["stock"])
def get_stock(drug_id: str, quantity: int | None = Query(None, gt=0), user: User = Depends(STOCK_ONE),
              session: Session = Depends(get_session)):
    s = _stock(session, drug_id)
    return stock_out(s, session.get(Drug, drug_id), quantity)


@router.post("/v1/stock/{drug_id}/receive", tags=["stock"])
def receive(drug_id: str, body: ReceiveIn, user: User = Depends(PH_ONLY), session: Session = Depends(get_session)):
    s = _stock(session, drug_id)
    s.on_hand += body.quantity
    s.updated_at = utcnow()
    session.add(StockMovement(drug_id=drug_id, delta=body.quantity, reason="receive", ref=body.batch_ref))
    _audit(session, user, "write", "stock", drug_id)
    session.commit()
    return stock_out(s, session.get(Drug, drug_id))


@router.put("/v1/stock/{drug_id}/reorder-level", tags=["stock"])
def set_reorder(drug_id: str, body: ReorderIn, user: User = Depends(PH_ONLY), session: Session = Depends(get_session)):
    s = _stock(session, drug_id)
    s.reorder_level = body.reorder_level
    s.updated_at = utcnow()
    _audit(session, user, "write", "stock", drug_id)
    session.commit()
    return stock_out(s, session.get(Drug, drug_id))
