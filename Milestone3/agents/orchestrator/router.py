"""Intent routing (06 7.3). Rules first; the model is only a fallback for roles with several intents and never
decides who may do what (roles are checked by code)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import BaseModel

from guardrails import norm


@dataclass(frozen=True)
class Intent:
    name: str
    agent: str
    skill: str
    roles: tuple[str, ...]
    needs: str | None            # context field required
    label: str
    pattern: str


INTENTS: list[Intent] = [
    Intent("reschedule", "concierge", "reschedule", ("patient", "receptionist"), None, "appointment",
           r"\b(reschedule|move|change|shift|postpone)\b.{0,40}\b(appointment|booking|slot)\b"),
    Intent("cancel", "concierge", "cancel", ("patient", "receptionist"), None, "appointment",
           r"\bcancel\b.{0,40}\b(appointment|booking|slot)\b|\bcancel my\b"),
    Intent("book", "concierge", "book", ("patient", "receptionist"), None, "appointment",
           r"\b(book|schedule|make|need|want|get|arrange)\b.{0,40}\b(appointment|doctor|slot|consultation|check-?up|specialist)\b|\bsee a (doctor|specialist)\b|\bappointment\b"),
    Intent("discharge_summary", "clinical_docs", "discharge_summary", ("doctor",), "encounter_id", "encounter id",
           r"\bdischarge\b"),
    Intent("encounter_summary", "clinical_docs", "encounter_summary", ("doctor",), "encounter_id", "encounter id",
           r"\b(summary|summari[sz]e|draft)\b"),
    Intent("lab_review", "lab_results", "review_result", ("doctor",), "order_id", "lab order id",
           r"\b(lab|labs|result|results|report|potassium|haemoglobin|hemoglobin|critical)\b"),
    Intent("pharmacy_check", "pharmacy_safety", "check_prescription", ("pharmacist", "doctor"), "prescription_id",
           "prescription id", r"\b(prescription|interaction|interactions|allerg\w*|dose|dosage|stock|drug|medicine)\b"),
    Intent("claim_precheck", "billing_insurance", "precheck_claim", ("billing_officer",), "invoice_id", "invoice id",
           r"\b(claim|pre-?check|insurance)\b"),
    Intent("bill_explain", "billing_insurance", "explain_bill", ("billing_officer",), "invoice_id", "invoice id",
           r"\b(explain|bill|invoice|charges?)\b"),
    Intent("ops_brief", "operations", "compose_brief", ("administrator",), None, "",
           r"\b(brief|briefing|surge|occupancy|operations|wait(ing)? times?)\b"),
    Intent("triage", "triage", "triage", ("nurse", "doctor"), None, "",
           r"\b(symptom|symptoms|complain\w*|pain|fever|cough|rash|triage|dizz\w*|vomit\w*|headache)\b"),
    Intent("faq", "concierge", "faq", ("patient", "receptionist"), None, "",
           r"\b(visiting|visitor|hours|open|opening|where|address|parking|insurance|cost|price|fee|tariff|policy|how (do|can) i|what (is|are))\b"),
]
BY_NAME = {i.name: i for i in INTENTS}
SINGLE_INTENT = {"nurse": "triage", "administrator": "ops_brief", "billing_officer": "bill_explain",
                 "pharmacist": "pharmacy_check"}
STOP = re.compile(r"^(stop|never ?mind|start over|forget it)$")
ID_PATTERNS = {"encounter_id": r"\bE-[0-9A-Za-z]{4,16}\b", "order_id": r"\bLO-[0-9A-Za-z]{4,16}\b",
               "prescription_id": r"\bRX-[0-9A-Za-z]{4,16}\b", "invoice_id": r"\bINV-[0-9A-Za-z]{4,16}\b",
               "admission_id": r"\bADM-[0-9A-Za-z]{4,16}\b", "appointment_id": r"\bA-[0-9A-Za-z]{4,16}\b"}
CAPABILITIES = {
    "patient": "booking, rescheduling or cancelling an appointment, and hospital information",
    "receptionist": "booking, rescheduling or cancelling appointments, and hospital information",
    "doctor": "encounter or discharge summaries, lab results, prescription checks and triage",
    "nurse": "triage of symptoms", "pharmacist": "prescription safety checks",
    "billing_officer": "bill explanations and claim pre-checks", "administrator": "the operations brief",
}


class IntentChoice(BaseModel):
    intent: str = "other"
    confidence: float = 0.0


def match_intent(message: str) -> Intent | None:
    t = norm(message)
    for i in INTENTS:
        if re.search(i.pattern, t):
            return i
    return None


def allowed_intents(role: str) -> list[Intent]:
    return [i for i in INTENTS if role in i.roles]


def find_ids(message: str, context: dict) -> dict:
    """context wins; missing ids are searched in the message."""
    out = dict(context or {})
    for k, pat in ID_PATTERNS.items():
        if not out.get(k):
            m = re.search(pat, message or "")
            if m:
                out[k] = m.group(0)
    return out
