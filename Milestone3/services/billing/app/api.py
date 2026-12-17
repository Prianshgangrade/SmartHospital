"""Billing REST endpoints bl1-bl17 (02 section 8)."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from common import logging as shlog
from common.audit import write_audit
from common.auth import User, current_user, patient_scope
from common.db import get_session, new_id, utcnow
from common.errors import (
    AppError,
    DepUnavailableError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RuleViolationError,
    ValidationAppError,
)
from common.events.outbox import add_event
from common.idempotency import idem_lookup, idem_store, require_idempotency_key
from common.pagination import PageParams, paginate
from common.pseudonym import patient_ref as make_ref
from services.billing.app import clients, invoicing, logic, pdf
from services.billing.app.deps import access, iso
from services.billing.app.models import (
    AdmissionState,
    Charge,
    Claim,
    ClaimDocument,
    Invoice,
    InvoiceLine,
    Payment,
    PreCheck,
    Tariff,
)
from services.billing.app.schemas import (
    ChargeIn,
    ClaimIn,
    DocIn,
    InsurerIn,
    InvoiceIn,
    PaymentIn,
    PrecheckIn,
    TariffIn,
    VoidIn,
)

router = APIRouter()
log = shlog.get_logger("billing")

BO = ("billing_officer",)
A_TARIFF_R = access(("billing_officer", "administrator", "doctor", "nurse"))
A_BO = access(BO)
A_CHARGES = access(("billing_officer", "administrator", "patient"), ("billing:read",))
A_INV_LIST = access(("billing_officer", "administrator", "patient"))
A_INV_ONE = access(("billing_officer", "administrator", "patient"), ("billing:read",))
A_PDF = access(("billing_officer", "patient"))
A_PRECHECK = access(BO, ("billing:claim:precheck", "billing:precheck"))
A_BO_AD = access(("billing_officer", "administrator"))


def _audit(session, user, action, rtype, rid, pid=None):
    write_audit(session, user, action, (rtype, rid), purpose="self_service" if user.role == "patient" else "billing",
                patient_ref=make_ref(pid) if pid else None)


# ---- serializers -----------------------------------------------------------
def tariff_out(t: Tariff) -> dict:
    return {"tariff_code": t.tariff_code, "description": t.description, "category": t.category,
            "unit_price": logic.fmt(t.unit_price_minor), "active": t.active}


def charge_out(c: Charge) -> dict:
    return {"charge_id": c.charge_id, "patient_id": c.patient_id, "encounter_id": c.encounter_id,
            "admission_id": c.admission_id, "tariff_code": c.tariff_code, "description": c.description,
            "category": c.category, "quantity": c.quantity, "unit_price": logic.fmt(c.unit_price_minor),
            "amount": logic.fmt(c.amount_minor), "status": c.status, "source": c.source, "invoice_id": c.invoice_id,
            "created_at": iso(c.created_at)}


def invoice_out(session: Session, i: Invoice, with_lines: bool = True) -> dict:
    o = {"invoice_id": i.invoice_id, "patient_id": i.patient_id, "type": i.type, "encounter_id": i.encounter_id,
         "admission_id": i.admission_id, "status": i.status, "currency": i.currency}
    if with_lines:
        lines = session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == i.invoice_id)
                                .order_by(InvoiceLine.line_no)).all()
        o["lines"] = [{"line_no": ln.line_no, "charge_id": ln.charge_id, "tariff_code": ln.tariff_code,
                       "description": ln.description, "category": ln.category, "quantity": ln.quantity,
                       "unit_price": logic.fmt(ln.unit_price_minor), "line_total": logic.fmt(ln.line_total_minor)}
                      for ln in lines]
    o.update({"subtotal": logic.fmt(i.subtotal_minor), "total": logic.fmt(i.total_minor),
              "paid_total": logic.fmt(i.paid_total_minor), "balance": logic.fmt(i.total_minor - i.paid_total_minor),
              "pdf_available": bool(i.blob_name), "issued_at": iso(i.issued_at), "issued_by_sub": i.issued_by_sub})
    return o


def payment_out(p: Payment) -> dict:
    return {"payment_id": p.payment_id, "invoice_id": p.invoice_id, "amount": logic.fmt(p.amount_minor),
            "method": p.method, "reference": p.reference, "received_by_sub": p.received_by_sub,
            "received_at": iso(p.received_at)}


def doc_out(d: ClaimDocument) -> dict:
    return {"document_id": d.document_id, "invoice_id": d.invoice_id, "doc_type": d.doc_type,
            "filename": d.filename, "registered_at": iso(d.registered_at)}


def precheck_out(p: PreCheck) -> dict:
    return {"precheck_id": p.precheck_id, "invoice_id": p.invoice_id, "patient_id": p.patient_id, "result": p.result,
            "findings": json.loads(p.findings_json), "checked_at": iso(p.checked_at)}


def claim_out(c: Claim) -> dict:
    return {"claim_id": c.claim_id, "invoice_id": c.invoice_id, "patient_id": c.patient_id, "status": c.status,
            "insurer_decision": c.insurer_decision, "insurer_reason_code": c.insurer_reason_code,
            "precheck_id": c.precheck_id, "submitted_by_sub": c.submitted_by_sub, "submitted_at": iso(c.submitted_at),
            "decided_at": iso(c.decided_at)}


def _invoice(session: Session, invoice_id: str) -> Invoice:
    i = session.get(Invoice, invoice_id)
    if i is None:
        raise NotFoundError("invoice not found")
    return i


# ---- tariff ----------------------------------------------------------------
@router.get("/v1/tariff", tags=["tariff"])
def list_tariff(category: str | None = None, q: str | None = None, pp: PageParams = Depends(),
                user: User = Depends(A_TARIFF_R), session: Session = Depends(get_session)):
    stmt = select(Tariff)
    if category:
        stmt = stmt.where(Tariff.category == category)
    if q:
        stmt = stmt.where(Tariff.description.ilike(f"%{q}%") | Tariff.tariff_code.ilike(f"%{q}%"))
    return paginate(session, stmt.order_by(Tariff.tariff_code), pp, tariff_out)


@router.put("/v1/tariff/{tariff_code}", tags=["tariff"])
def put_tariff(tariff_code: str, body: TariffIn, user: User = Depends(A_BO), session: Session = Depends(get_session)):
    t = session.get(Tariff, tariff_code)
    if t is None:
        t = Tariff(tariff_code=tariff_code, description=body.description, category=body.category,
                   unit_price_minor=0)
        session.add(t)
    t.description, t.category, t.active = body.description, body.category, body.active
    t.unit_price_minor = logic.parse_money(body.unit_price)
    t.updated_at, t.updated_by_sub = utcnow(), user.sub
    _audit(session, user, "write", "tariff", tariff_code)
    session.commit()
    return tariff_out(t)


# ---- charges ---------------------------------------------------------------
@router.get("/v1/charges", tags=["charges"])
def list_charges(patient_id: str | None = None, encounter_id: str | None = None, admission_id: str | None = None,
                 invoice_id: str | None = None, status: str | None = None, pp: PageParams = Depends(),
                 user: User = Depends(A_CHARGES), session: Session = Depends(get_session)):
    if user.role == "patient":
        patient_id = patient_id or user.patient_id
        patient_scope(user, patient_id)
    if not any([patient_id, encounter_id, admission_id, invoice_id]):
        raise ValidationAppError("one filter is required",
                                 [{"field": "patient_id", "issue": "one of patient_id, encounter_id, admission_id, "
                                                                   "invoice_id is required"}])
    stmt = select(Charge)
    for col, v in ((Charge.patient_id, patient_id), (Charge.encounter_id, encounter_id),
                   (Charge.admission_id, admission_id), (Charge.invoice_id, invoice_id), (Charge.status, status)):
        if v:
            stmt = stmt.where(col == v)
    res = paginate(session, stmt.order_by(Charge.created_at, Charge.charge_id), pp, charge_out)
    _audit(session, user, "read", "charge", None, patient_id)
    session.commit()
    return res


@router.post("/v1/charges", status_code=201, tags=["charges"])
def create_charge(body: ChargeIn, user: User = Depends(A_BO), session: Session = Depends(get_session)):
    t = session.get(Tariff, body.tariff_code)
    if t is None:
        raise NotFoundError("tariff code not found")
    if not t.active:
        raise RuleViolationError("tariff code is inactive")
    ch = Charge(charge_id=new_id("CH-"), patient_id=body.patient_id, encounter_id=body.encounter_id,
                admission_id=body.admission_id, tariff_code=t.tariff_code, description=t.description,
                category=t.category, quantity=body.quantity, unit_price_minor=t.unit_price_minor,
                amount_minor=logic.line_total(body.quantity, t.unit_price_minor), status="pending", source="manual",
                line_key=f"manual-{new_id()}", created_by_sub=user.sub)
    session.add(ch)
    _audit(session, user, "write", "charge", ch.charge_id, body.patient_id)
    session.commit()
    return charge_out(ch)


@router.post("/v1/charges/{charge_id}/void", tags=["charges"])
def void_charge(charge_id: str, body: VoidIn, user: User = Depends(A_BO), session: Session = Depends(get_session)):
    ch = session.get(Charge, charge_id)
    if ch is None:
        raise NotFoundError("charge not found")
    if ch.status != "pending":
        raise InvalidStateError("only pending charges can be voided")
    ch.status, ch.void_reason = "void", body.reason
    _audit(session, user, "write", "charge", charge_id, ch.patient_id)
    session.commit()
    return charge_out(ch)


# ---- invoices --------------------------------------------------------------
@router.post("/v1/invoices", status_code=201, tags=["invoices"])
def create_invoice(body: InvoiceIn, user: User = Depends(A_BO), session: Session = Depends(get_session)):
    if body.type == "opd" and not body.encounter_id:
        raise ValidationAppError("encounter_id required for opd", [{"field": "encounter_id", "issue": "required"}])
    if body.type == "ipd":
        if not body.admission_id:
            raise ValidationAppError("admission_id required for ipd", [{"field": "admission_id", "issue": "required"}])
        st = session.get(AdmissionState, body.admission_id)
        if st is None or st.status != "closed":
            raise InvalidStateError("admission is not discharged")
    inv = invoicing.generate_invoice(session, patient_id=body.patient_id, inv_type=body.type,
                                     encounter_id=body.encounter_id, admission_id=body.admission_id,
                                     issued_by=user.sub, origin="MANUAL")
    _audit(session, user, "write", "invoice", inv.invoice_id, body.patient_id)
    out = invoice_out(session, inv)
    session.commit()
    return out


@router.get("/v1/invoices", tags=["invoices"])
def list_invoices(patient_id: str | None = None, status: str | None = None, type: str | None = None,
                  pp: PageParams = Depends(), user: User = Depends(A_INV_LIST),
                  session: Session = Depends(get_session)):
    if user.role == "patient":
        patient_id = patient_id or user.patient_id
        patient_scope(user, patient_id)
    stmt = select(Invoice)
    for col, v in ((Invoice.patient_id, patient_id), (Invoice.status, status), (Invoice.type, type)):
        if v:
            stmt = stmt.where(col == v)
    res = paginate(session, stmt.order_by(Invoice.issued_at.desc(), Invoice.invoice_id), pp,
                   lambda i: invoice_out(session, i, with_lines=False))
    _audit(session, user, "read", "invoice", None, patient_id)
    session.commit()
    return res


@router.get("/v1/invoices/{invoice_id}", tags=["invoices"])
def get_invoice(invoice_id: str, user: User = Depends(A_INV_ONE), session: Session = Depends(get_session)):
    inv = _invoice(session, invoice_id)
    patient_scope(user, inv.patient_id)
    _audit(session, user, "read", "invoice", invoice_id, inv.patient_id)
    session.commit()
    return invoice_out(session, inv)


@router.get("/v1/invoices/{invoice_id}/pdf", tags=["invoices"])
def get_invoice_pdf(invoice_id: str, user: User = Depends(A_PDF), session: Session = Depends(get_session)):
    inv = _invoice(session, invoice_id)
    patient_scope(user, inv.patient_id)
    data = pdf.load_pdf(invoice_id) if inv.blob_name else None
    if data is None:
        raise DepUnavailableError("invoice storage unavailable")
    _audit(session, user, "read", "invoice_pdf", invoice_id, inv.patient_id)
    session.commit()
    return Response(content=data, media_type="application/pdf")


# ---- payments --------------------------------------------------------------
@router.post("/v1/payments", status_code=201, tags=["payments"])
def create_payment(body: PaymentIn, request: Request, user: User = Depends(A_BO),
                   session: Session = Depends(get_session)):
    key = require_idempotency_key(request)
    payload = body.model_dump()
    hit = idem_lookup(session, key, user.sub, "POST", "/v1/payments", payload)
    if hit:
        return JSONResponse(hit[1], status_code=hit[0], headers={"Idempotent-Replay": "true"})
    inv = _invoice(session, body.invoice_id)
    if inv.status not in ("issued", "partially_paid"):
        raise InvalidStateError("invoice is not payable")
    amount = logic.parse_money(body.amount)
    balance = inv.total_minor - inv.paid_total_minor
    if amount <= 0 or amount > balance:
        raise RuleViolationError("amount exceeds the invoice balance" if amount > 0 else "amount must be positive")
    pay = Payment(payment_id=new_id("PAY-"), invoice_id=inv.invoice_id, amount_minor=amount, method=body.method,
                  reference=body.reference, received_by_sub=user.sub)
    session.add(pay)
    inv.paid_total_minor += amount
    inv.status = logic.invoice_status_after_payment(inv.total_minor, inv.paid_total_minor)
    add_event(session, "PaymentReceived",
              {"payment_id": pay.payment_id, "invoice_id": inv.invoice_id, "patient_id": inv.patient_id,
               "amount_minor": amount, "currency": "INR", "method": body.method, "invoice_status": inv.status,
               "balance_minor": inv.total_minor - inv.paid_total_minor}, patient_id=inv.patient_id)
    _audit(session, user, "write", "payment", pay.payment_id, inv.patient_id)
    out = payment_out(pay)
    idem_store(session, key, user.sub, "POST", "/v1/payments", payload, 201, out)
    session.commit()
    return out


@router.get("/v1/invoices/{invoice_id}/payments", tags=["payments"])
def list_payments(invoice_id: str, user: User = Depends(A_INV_LIST), session: Session = Depends(get_session)):
    inv = _invoice(session, invoice_id)
    patient_scope(user, inv.patient_id)
    rows = session.scalars(select(Payment).where(Payment.invoice_id == invoice_id)
                           .order_by(Payment.received_at, Payment.payment_id)).all()
    _audit(session, user, "read", "payment", invoice_id, inv.patient_id)
    session.commit()
    return {"items": [payment_out(p) for p in rows]}


# ---- claims ----------------------------------------------------------------
@router.post("/v1/claims/documents", status_code=201, tags=["claims"])
def add_document(body: DocIn, user: User = Depends(A_BO), session: Session = Depends(get_session)):
    inv = _invoice(session, body.invoice_id)
    d = ClaimDocument(document_id=new_id("CD-"), invoice_id=inv.invoice_id, doc_type=body.doc_type,
                      filename=body.filename)
    session.add(d)
    _audit(session, user, "write", "claim_document", d.document_id, inv.patient_id)
    session.commit()
    return doc_out(d)


@router.post("/v1/claims/precheck", tags=["claims"])
def precheck(body: PrecheckIn, user: User = Depends(A_PRECHECK), session: Session = Depends(get_session)):
    inv = _invoice(session, body.invoice_id)
    docs = {d.doc_type for d in session.scalars(select(ClaimDocument).where(ClaimDocument.invoice_id == inv.invoice_id))}
    lines = []
    for ln in session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == inv.invoice_id)):
        t = session.get(Tariff, ln.tariff_code)
        lines.append({"tariff_code": ln.tariff_code, "category": ln.category, "line_total_minor": ln.line_total_minor,
                      "tariff_active": bool(t and t.active)})
    try:
        insurance, known = clients.get_insurance(inv.patient_id), True
    except AppError as e:  # patient-service down: skip the insurance rule, do not fail the pre-check
        log.warning("precheck.insurance_unavailable", error_code=e.code)
        insurance, known = None, False
    findings = logic.run_precheck(inv.type, docs, insurance, known, (inv.issued_at or utcnow()).date(), lines,
                                  inv.total_minor)
    pc = PreCheck(precheck_id=new_id("PC-"), invoice_id=inv.invoice_id, patient_id=inv.patient_id,
                  result=logic.precheck_result(findings), findings_json=json.dumps(findings))
    session.add(pc)
    _audit(session, user, "read", "claim_precheck", pc.precheck_id, inv.patient_id)
    session.commit()
    return precheck_out(pc)


@router.post("/v1/claims", status_code=201, tags=["claims"])
def submit_claim(body: ClaimIn, user: User = Depends(A_BO), session: Session = Depends(get_session)):
    inv = _invoice(session, body.invoice_id)
    pc = session.get(PreCheck, body.precheck_id)
    if pc is None or pc.invoice_id != inv.invoice_id:
        raise NotFoundError("precheck not found")
    active = session.scalars(select(Claim).where(Claim.invoice_id == inv.invoice_id,
                                                 Claim.status.in_(["approved", "submitted"]))).first()
    if active:
        raise InvalidStateError("a claim for this invoice is already approved or submitted")
    latest = session.scalars(select(PreCheck).where(PreCheck.invoice_id == inv.invoice_id)
                             .order_by(PreCheck.checked_at.desc(), PreCheck.precheck_id.desc())).first()
    if pc.result != "ready" or (latest and latest.checked_at > pc.checked_at):
        raise RuleViolationError("precheck is not ready or is stale")
    try:
        ins = clients.get_insurance(inv.patient_id)
    except AppError:
        ins = None
    decision, code = logic.insurer_decision((ins or {}).get("policy_number"), inv.total_minor)
    now = utcnow()
    cl = Claim(claim_id=new_id("CL-"), invoice_id=inv.invoice_id, patient_id=inv.patient_id, status=decision,
               insurer_decision=decision, insurer_reason_code=code, precheck_id=pc.precheck_id,
               submitted_by_sub=user.sub, submitted_at=now, decided_at=now)
    session.add(cl)
    _audit(session, user, "write", "claim", cl.claim_id, inv.patient_id)
    session.commit()
    return claim_out(cl)


@router.get("/v1/claims/{claim_id}", tags=["claims"])
def get_claim(claim_id: str, user: User = Depends(A_BO_AD), session: Session = Depends(get_session)):
    cl = session.get(Claim, claim_id)
    if cl is None:
        raise NotFoundError("claim not found")
    _audit(session, user, "read", "claim", claim_id, cl.patient_id)
    session.commit()
    return claim_out(cl)


@router.get("/v1/claims", tags=["claims"])
def list_claims(invoice_id: str | None = None, status: str | None = None, pp: PageParams = Depends(),
                user: User = Depends(A_BO_AD), session: Session = Depends(get_session)):
    stmt = select(Claim)
    if invoice_id:
        stmt = stmt.where(Claim.invoice_id == invoice_id)
    if status:
        stmt = stmt.where(Claim.status == status)
    res = paginate(session, stmt.order_by(Claim.submitted_at.desc(), Claim.claim_id), pp, claim_out)
    _audit(session, user, "read", "claim", None)
    session.commit()
    return res


def _any_bo_or_service(user: User = Depends(current_user)) -> User:
    if user.role not in ("billing_officer", "service"):
        raise ForbiddenError("access denied")
    return user


@router.post("/v1/mock-insurer/claims", tags=["claims"])
def mock_insurer(body: InsurerIn, user: User = Depends(_any_bo_or_service)):
    d, code = logic.insurer_decision(body.policy_number, logic.parse_money(body.amount))
    return {"decision": d, "reason_code": code}
