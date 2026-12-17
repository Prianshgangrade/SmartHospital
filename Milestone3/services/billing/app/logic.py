"""Pure billing rules (02 section 8, 05 section 4.10). Integers in minor units; money strings only at the edge."""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

MONEY_RE = re.compile(r"^\d{1,12}(\.\d{1,2})?$")

REQUIRED_DOCS = {"opd": ["claim_form", "id_proof"],
                 "ipd": ["claim_form", "id_proof", "discharge_summary", "pre_authorization"]}
DOC_RULE = {"opd": "CLM-DOC-OPD", "ipd": "CLM-DOC-IPD"}
HIGH_AMOUNT_MINOR = 20000000  # 200000.00


def fmt(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


def parse_money(s: str) -> int:
    if not isinstance(s, str) or not MONEY_RE.match(s):
        raise ValueError("bad money")
    try:
        return int((Decimal(s) * 100).to_integral_value())
    except InvalidOperation:  # pragma: no cover
        raise ValueError("bad money")


def category_for(code: str) -> str:
    for p, c in (("CONS-", "consultation"), ("LAB-", "lab"), ("PROC-", "procedure"), ("BED-", "stay")):
        if code.startswith(p):
            return c
    return "medicine"


def stay_days(admitted_at: datetime, discharged_at: datetime) -> int:
    """Calendar-day count of a stay: ceil(hours / 24), minimum 1."""
    return max(1, math.ceil((discharged_at - admitted_at).total_seconds() / 86400))


def line_total(quantity: int, unit_price_minor: int) -> int:
    return quantity * unit_price_minor


def totals(line_totals: list[int], paid_minor: int = 0) -> dict:
    sub = sum(line_totals)
    return {"subtotal": sub, "total": sub, "paid_total": paid_minor, "balance": sub - paid_minor}


def invoice_status_after_payment(total: int, paid: int) -> str:
    return "paid" if paid >= total else "partially_paid"


def insurer_decision(policy_number: str | None, amount_minor: int) -> tuple[str, str]:
    """Mock insurer (bl17), deterministic."""
    if amount_minor > HIGH_AMOUNT_MINOR:
        return "queried", "HIGH_AMOUNT"
    if (policy_number or "").startswith("REJ"):
        return "rejected", "POLICY_INACTIVE"
    return "approved", "OK"


def finding(code, severity, message, rule_id, doc_type=None, source_ref="claim-rules"):
    return {"code": code, "severity": severity, "message": message, "doc_type": doc_type, "rule_id": rule_id,
            "source_ref": source_ref}


def run_precheck(inv_type: str, doc_types: set[str], insurance: dict | None, insurance_known: bool,
                 invoice_date: date, lines: list[dict], total_minor: int) -> list[dict]:
    """lines: [{tariff_code, category, line_total_minor, tariff_active(bool)}]. insurance_known False = lookup failed
    (rule skipped). Findings: blocking first, then rule_id, then message."""
    out: list[dict] = []
    if insurance_known:
        if not insurance:
            out.append(finding("INSURANCE_MISSING", "blocking", "no insurance policy on file", "CLM-INS"))
        else:
            vt = insurance.get("valid_to")
            if vt:
                try:
                    if date.fromisoformat(str(vt)[:10]) < invoice_date:
                        out.append(finding("INSURANCE_EXPIRED", "blocking", "insurance policy has expired", "CLM-INS"))
                except ValueError:
                    pass
    for d in REQUIRED_DOCS[inv_type]:
        if d not in doc_types:
            out.append(finding("MISSING_DOCUMENT", "blocking", f"{d} is missing", DOC_RULE[inv_type], doc_type=d))
    for ln in lines:
        if ln["category"] != "medicine" and not ln["tariff_active"]:
            out.append(finding("CODING_MISSING", "blocking", f"{ln['tariff_code']} has no active tariff code",
                               "CLM-COD", source_ref="tariff"))
    if sum(ln["line_total_minor"] for ln in lines) != total_minor:
        out.append(finding("AMOUNT_MISMATCH", "blocking", "invoice total differs from the sum of lines", "CLM-AMT"))
    out.sort(key=lambda f: (0 if f["severity"] == "blocking" else 1, f["rule_id"], f["message"]))
    return out


def precheck_result(findings: list[dict]) -> str:
    return "issues_found" if any(f["severity"] == "blocking" for f in findings) else "ready"
