"""Invoice generation shared by the REST endpoint (bl6) and the PatientDischarged consumer."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from common import logging as shlog
from common import metrics
from common.db import new_id, utcnow
from common.errors import RuleViolationError
from common.events.outbox import add_event
from services.billing.app import logic, pdf
from services.billing.app.models import Charge, Invoice, InvoiceLine, PatientAccount

log = shlog.get_logger("billing")


def pending_charges(session: Session, patient_id: str, inv_type: str, encounter_id: str | None,
                    admission_id: str | None) -> list[Charge]:
    stmt = select(Charge).where(Charge.patient_id == patient_id, Charge.status == "pending")
    if inv_type == "ipd":
        stmt = stmt.where(Charge.admission_id == admission_id)
    else:
        stmt = stmt.where(Charge.encounter_id == encounter_id, Charge.admission_id.is_(None))
    return list(session.scalars(stmt.order_by(Charge.created_at, Charge.charge_id)))


def generate_invoice(session: Session, *, patient_id: str, inv_type: str, encounter_id: str | None,
                     admission_id: str | None, issued_by: str, origin: str = "AUTO", emit: bool = True,
                     charges: list[Charge] | None = None) -> Invoice:
    charges = charges if charges is not None else pending_charges(session, patient_id, inv_type, encounter_id,
                                                                  admission_id)
    if not charges:
        raise RuleViolationError("no pending charges to invoice")
    inv = Invoice(invoice_id=new_id("INV-"), patient_id=patient_id, type=inv_type, encounter_id=encounter_id,
                  admission_id=admission_id, origin=origin, status="issued", currency="INR",
                  subtotal_minor=0, total_minor=0, issued_by_sub=issued_by, issued_at=utcnow())
    session.add(inv)
    session.flush()
    totals_in = []
    for n, ch in enumerate(charges, 1):
        lt = logic.line_total(ch.quantity, ch.unit_price_minor)
        totals_in.append(lt)
        session.add(InvoiceLine(invoice_id=inv.invoice_id, line_no=n, charge_id=ch.charge_id,
                                tariff_code=ch.tariff_code, description=ch.description, category=ch.category,
                                quantity=ch.quantity, unit_price_minor=ch.unit_price_minor, line_total_minor=lt))
        ch.status, ch.invoice_id = "invoiced", inv.invoice_id
    t = logic.totals(totals_in)
    inv.subtotal_minor, inv.total_minor = t["subtotal"], t["total"]
    assert inv.total_minor == sum(totals_in)
    text = [f"INVOICE {inv.invoice_id}", f"Patient {patient_id}   Type {inv_type}   Currency INR", ""]
    for n, ch in enumerate(charges, 1):
        text.append(f"{n:>2}. {ch.tariff_code[:20]:<20} x{ch.quantity:<3} {logic.fmt(ch.unit_price_minor):>10} "
                    f"{logic.fmt(logic.line_total(ch.quantity, ch.unit_price_minor)):>10}")
    text += ["", f"Subtotal {logic.fmt(inv.subtotal_minor)}", f"Total    {logic.fmt(inv.total_minor)}"]
    inv.blob_name = pdf.save_pdf(inv.invoice_id, pdf.make_pdf(text))
    session.flush()
    if emit:
        acct = session.get(PatientAccount, patient_id)
        add_event(session, "InvoiceGenerated",
                  {"invoice_id": inv.invoice_id, "patient_id": patient_id, "invoice_type": inv_type,
                   "encounter_id": encounter_id, "admission_id": admission_id, "amount_minor": inv.total_minor,
                   "currency": "INR", "line_count": len(charges),
                   "payer_type": acct.payer_type if acct else "self"},
                  patient_id=patient_id,
                  correlation_id=f"c-adm-{admission_id}" if admission_id else None)
    metrics.add("sh.invoices.generated", 1, type=inv_type)
    log.info("invoice.generated", status="issued", operation="generate_invoice")
    return inv
