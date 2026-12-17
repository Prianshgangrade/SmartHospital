"""Pure helpers and domain rules for the EMR service."""
from __future__ import annotations

import json
from datetime import datetime

# Known lab test codes (05 section 4.6). Duplicated from the lab catalogue on purpose (no cross-service import).
KNOWN_TEST_CODES = set(
    "HGB WBC PLT HCT NA K CL GLU CREA UREA CA ALT AST BILT ALB TROPI HBA1C CHOL LDL HDL TG TSH FT4 INR RBC MCV ESR "
    "CRP ALP GGT URIC MG PHOS AMYL LIPASE CK LDH FERR B12 VITD".split())

NURSE_NOTE_KINDS = {"nursing", "triage"}


def ts(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def unknown_tests(tests: list[str]) -> list[str]:
    return [t for t in tests if t not in KNOWN_TEST_CODES]


def nurse_may_write_kind(kind: str) -> bool:
    return kind in NURSE_NOTE_KINDS


def consult_service_code(department_code: str | None) -> str:
    return "CONS-" + (department_code or "GENMED")


def closing_services(enc_type: str, department_code: str | None) -> list[dict]:
    """Billable services of a closed encounter: one consultation for OPD, none for IPD (stay billed by bed-ward)."""
    if enc_type == "opd":
        return [{"service_code": consult_service_code(department_code), "quantity": 1}]
    return []


def dumps(v) -> str:
    return json.dumps(v, separators=(",", ":"))


def loads(s: str | None, default=None):
    return json.loads(s) if s else default
