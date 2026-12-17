"""Pure helpers for identity: password hashing, role catalogue, scope rules (02 section 1)."""
from __future__ import annotations

import hashlib
import hmac
import os

from common.auth import PERMISSIONS

USER_ROLES = ["patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist", "billing_officer",
              "administrator", "sre"]

ROLE_DESCRIPTIONS = {
    "patient": "Patient; own records only", "receptionist": "Front desk registration and booking",
    "doctor": "Treating doctor", "nurse": "Nursing staff", "lab_technician": "Laboratory technician",
    "pharmacist": "Pharmacy staff", "billing_officer": "Billing and claims", "administrator": "Platform administrator",
    "sre": "Site reliability; telemetry and failed work only", "service": "Machine tokens only",
}
OWN_SUFFIX_ROLE = "patient"

# 02 section 1.4: allowed scopes per service client
_ORCH_SCOPES = ["patient:contact:read", "lab:results:read", "lab:ref:read", "lab:draft:write", "emr:read",
                "emr:draft:write", "pharmacy:rx:read", "pharmacy:stock:read", "billing:read",
                "billing:claim:precheck", "notify:send", "ops:read"]
CLIENT_SCOPES: dict[str, list[str]] = {
    "identity-service": [], "patient-service": [], "doctor-staff-service": [], "appointment-service": [],
    "emr-service": ["lab:results:read"], "lab-service": [], "pharmacy-service": [],
    "billing-service": ["patient:insurance:read"],
    "bed-ward-service": [],
    "notification-service": ["patient:contact:read", "staff:contact:read"],
    "orchestrator": _ORCH_SCOPES,
}

_PBKDF_ITER = 120_000


def hash_password(pw: str) -> str:
    try:
        from argon2 import PasswordHasher
        return PasswordHasher().hash(pw)
    except ImportError:  # fallback keeps the service runnable without argon2-cffi
        salt = os.urandom(16)
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, _PBKDF_ITER)
        return f"pbkdf2${salt.hex()}${dk.hex()}"


def verify_password(pw: str, hashed: str) -> bool:
    if hashed.startswith("pbkdf2$"):
        _, salt, dk = hashed.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), _PBKDF_ITER).hex()
        return hmac.compare_digest(got, dk)
    try:
        from argon2 import PasswordHasher
        return bool(PasswordHasher().verify(hashed, pw))
    except Exception:
        return False


def role_permissions(role: str) -> list[str]:
    own = {"patient:R", "patient:W", "appt:R", "appt:W", "emr:Rsum", "lab:Rrel", "bill:R"}
    out = []
    for p in sorted(PERMISSIONS.get(role, set())):
        out.append(p + "(O)" if role == OWN_SUFFIX_ROLE and p in own else p)
    return out


def check_binding(role: str, patient_id: str | None, doctor_id: str | None) -> bool:
    """True when the id bindings are legal for the role (02 id7)."""
    if patient_id and role != "patient":
        return False
    if doctor_id and role != "doctor":
        return False
    return True


def resolve_scopes(allowed: list[str], requested: str | None) -> tuple[list[str], list[str]]:
    """Returns (granted, rejected). No request -> all allowed."""
    if not requested or not requested.strip():
        return list(allowed), []
    req = requested.split()
    bad = [s for s in req if s not in allowed]
    return [s for s in req if s in allowed], bad
