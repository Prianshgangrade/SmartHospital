"""Access dependencies + audit helper (deny by default, permission codes from common.auth)."""
from __future__ import annotations

from fastapi import Depends, Request

from common import auth
from common.audit import write_audit
from common.errors import ValidationAppError
from common.pseudonym import patient_ref

PURPOSES = {"registration", "scheduling", "treatment", "diagnostics", "dispensing", "billing", "bed_management",
            "operations", "self_service", "security_admin"}
DEFAULT_PURPOSE = "diagnostics"


def access(*perms: str, scope: str | None = None, roles: tuple[str, ...] = ()):
    """Human: any of perms (or role in roles). Service token: must hold `scope` (when given)."""
    def dep(request: Request, user: auth.User = Depends(auth.current_user)) -> auth.User:
        if user.role == "service":
            if scope and scope in user.scopes:
                return user
            auth._deny(request, user, "forbidden_scope", "scope")
        if user.role in roles or any(auth.has_permission(user, p) for p in perms):
            return user
        auth._deny(request, user, "forbidden_role", "permission")
        return user
    return dep


def audit(session, request: Request, user, action: str, rtype: str, rid: str | None, patient_id: str | None) -> None:
    purpose = request.headers.get("x-purpose")
    if purpose and purpose not in PURPOSES:
        raise ValidationAppError("unknown X-Purpose", [{"field": "X-Purpose", "issue": "unknown value"}])
    purpose = purpose or ("self_service" if user.role == "patient" else DEFAULT_PURPOSE)
    write_audit(session, user, action, (rtype, rid), purpose=purpose, patient_ref=patient_ref(patient_id))
