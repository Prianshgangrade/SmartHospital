"""Pure domain helpers for patient-service (05 section 4.2 duplicate rule, 02 section 2 views)."""
from __future__ import annotations

import re
import unicodedata
from datetime import date

PURPOSES = {"registration", "scheduling", "treatment", "diagnostics", "dispensing", "billing", "bed_management",
            "operations", "self_service", "security_admin"}
CONTACT_FIELDS = {"phone", "email", "address", "preferred_channel", "preferred_language", "emergency_contacts"}
MATCH_FIELDS = ["full_name", "date_of_birth", "phone"]


def name_key(full_name: str) -> str:
    s = unicodedata.normalize("NFKD", full_name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9 ]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def phone_key(phone: str) -> str:
    return re.sub(r"\D", "", phone)[-10:]


def dup_key(full_name: str, dob: date, phone: str) -> str:
    return f"{name_key(full_name)}|{dob.isoformat()}|{phone_key(phone)}"


def is_duplicate(a: tuple[str, date, str], b: tuple[str, date, str]) -> bool:
    """Training rule (05 4.2): name_key, dob and phone_key all equal."""
    return dup_key(*a) == dup_key(*b)


def view_for_role(role: str) -> str:
    """full (with insurance) | clinical (no insurance) | minimal."""
    if role in ("patient", "receptionist"):
        return "full"
    if role in ("doctor", "nurse"):
        return "clinical"
    return "minimal"


def sex_ok(v: str) -> bool:
    return v in ("female", "male", "other")
