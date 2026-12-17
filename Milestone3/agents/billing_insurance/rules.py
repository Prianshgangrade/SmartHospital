"""Deterministic code of AG-006: finding normalisation, anomalies, figures, template text (06 5.6)."""
from __future__ import annotations

import re

from agents.billing_insurance.money import fmt, get_minor

RULE_ALIASES = {"MISSING_DOCUMENT": "DOC_MISSING", "INSURANCE_MISSING": "POLICY_MISSING",
                "INSURANCE_EXPIRED": "POLICY_EXPIRED", "CODING_MISSING": "CODING_NO_DIAGNOSIS",
                "AMOUNT_MISMATCH": "AMOUNT_MISMATCH"}
KNOWN = {"DOC_MISSING", "POLICY_MISSING", "POLICY_INACTIVE", "POLICY_EXPIRED", "CODING_NO_DIAGNOSIS",
         "CODING_INVALID_ICD", "CODING_DUPLICATE_LINE", "CODING_UNKNOWN_TARIFF", "AMOUNT_ABOVE_SUM_INSURED",
         "AMOUNT_MISMATCH"}


def _kb_for(rule: str, inv_type: str) -> str | None:
    by_type = "kb-tariff-003" if str(inv_type).lower() == "ipd" else "kb-tariff-002"
    if rule == "DOC_MISSING" or rule in ("CODING_NO_DIAGNOSIS", "CODING_INVALID_ICD"):
        return by_type
    if rule.startswith("POLICY_") or rule == "AMOUNT_ABOVE_SUM_INSURED":
        return "kb-tariff-004"
    if rule in ("CODING_DUPLICATE_LINE", "CODING_UNKNOWN_TARIFF"):
        return "kb-tariff-001"
    return None


def normalise_findings(raw: list[dict], inv_type: str) -> list[dict]:
    """Accept the 05 spelling (rule_id/BLOCKER) and the 02 spelling (code/blocking); output 05 names, BLOCKER first."""
    out = []
    for f in raw or []:
        code, rid = f.get("code"), f.get("rule_id")
        rule = RULE_ALIASES.get(code) or (rid if rid in KNOWN else None) or code or rid or "UNKNOWN"
        sev = "BLOCKER" if str(f.get("severity", "")).lower() in ("blocker", "blocking") else "WARNING"
        detail = dict(f["detail"]) if isinstance(f.get("detail"), dict) else None
        if f.get("doc_type"):
            detail = {**(detail or {}), "doc_type": str(f["doc_type"]).upper()}
        out.append({"rule_id": rule, "severity": sev, "message": f.get("message", ""), "detail": detail,
                    "source_ref": f.get("source_ref"), "kb_id": _kb_for(rule, inv_type)})
    out.sort(key=lambda x: 0 if x["severity"] == "BLOCKER" else 1)
    return out


def anomalies(inv: dict, charges: list[dict]) -> list[dict]:
    out = []
    lines = inv.get("lines") or []
    sub, tot = get_minor(inv, "subtotal"), get_minor(inv, "total")
    tax, disc = get_minor(inv, "tax_total") or 0, get_minor(inv, "discount_total") or get_minor(inv, "discount") or 0
    lsum = sum(get_minor(ln, "line_total") or 0 for ln in lines)
    if sub is not None and lines and lsum != sub:
        out.append({"code": "TOTAL_MISMATCH", "detail": f"sum of lines {fmt(lsum)} differs from subtotal {fmt(sub)}"})
    elif sub is not None and tot is not None and tot != sub + tax - disc:
        out.append({"code": "TOTAL_MISMATCH", "detail": f"total {fmt(tot)} differs from subtotal plus tax minus discount"})
    if charges:
        by_id = {c.get("charge_id"): get_minor(c, "amount") for c in charges}
        for ln in lines:
            cid = ln.get("charge_id")
            if cid is not None and (cid not in by_id or by_id[cid] != get_minor(ln, "line_total")):
                out.append({"code": "LINE_CHARGE_MISMATCH", "detail": f"line {ln.get('line_no')} has no matching charge"})
    return out


def invoice_figures(inv: dict) -> set[int]:
    """Every line total, tax, discount, subtotal, total, paid, balance (absent fields skipped)."""
    figs = set()
    for ln in inv.get("lines") or []:
        for k in ("line_total", "unit_price"):
            v = get_minor(ln, k)
            if v is not None:
                figs.add(v)
    for k in ("subtotal", "tax_total", "discount_total", "discount", "total", "paid_total", "paid", "balance"):
        v = get_minor(inv, k)
        if v is not None:
            figs.add(v)
    return figs


def allowed_counts(inv: dict, n_findings: int) -> set[int]:
    """Non-monetary integers an explanation may mention (counts, quantities, line numbers), in the x100 domain."""
    nums = {0, 1, 2, 3, n_findings, len(inv.get("lines") or [])}
    for ln in inv.get("lines") or []:
        nums.add(int(ln.get("quantity") or 0))
        nums.add(int(ln.get("line_no") or 0))
    return {n * 100 for n in nums}


_STRIP = re.compile(r"\b[A-Za-z]{1,6}-\d[\w-]*|\b\d{4}-\d{2}-\d{2}\b|\b[A-Z]\d{2}(?:\.\d+)?\b")


def strip_ids(text: str) -> str:
    return _STRIP.sub(" ", text or "")


def template_explanation(inv: dict, findings: list[dict]) -> tuple[str, list[dict]]:
    lines = inv.get("lines") or []
    parts = [f"{k} {fmt(v)}" for k, v in (("Subtotal", get_minor(inv, "subtotal")), ("tax", get_minor(inv, "tax_total")),
                                           ("discount", get_minor(inv, "discount_total") if get_minor(inv, "discount_total") is not None else get_minor(inv, "discount")),
                                           ("total", get_minor(inv, "total")), ("paid", get_minor(inv, "paid_total")),
                                           ("balance", get_minor(inv, "balance"))) if v is not None]
    head = f"Invoice {inv.get('invoice_id')}: {len(lines)} items. " + ", ".join(parts) + "."
    lines_out = []
    body = []
    for ln in lines:
        t = f"{ln.get('description')} x {ln.get('quantity')} = {fmt(get_minor(ln, 'line_total') or 0)}"
        body.append(t)
        lines_out.append({"line_no": int(ln.get("line_no") or len(lines_out) + 1), "text": t[:200]})
    sentences = [f["message"] for f in findings if f.get("message")]
    text = " ".join([head, *[b + "." for b in body], *sentences])
    return text[:1500], lines_out


def first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0]
