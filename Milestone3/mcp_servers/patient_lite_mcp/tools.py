"""patient-lite-mcp tool (06 2.2): get_patient_contact -> pt8, reduced and masked (raw phone/e-mail never leave)."""
from common.mcp import ToolSpec
from mcp_servers.backend import client, rest


def _pt():
    return client("PATIENT_URL", "http://localhost:8102", "patient-service")


def mask_phone(phone: str | None) -> str:
    """+919800000101 -> +91******0101 (keeps '+', the 2-digit country code and the last 4 digits)."""
    p = (phone or "").strip()
    if len(p) <= 4:
        return "*" * len(p)
    head = p[:3] if p.startswith("+") and len(p) > 7 else ("+" if p.startswith("+") else "")
    return head + "*" * (len(p) - len(head) - 4) + p[-4:]


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    return f"{local[:1]}***@{domain}"


async def get_patient_contact(caller, patient_id: str):
    d = await rest(_pt(), "GET", f"/v1/patients/{patient_id}/contact", caller)
    return {"patient_id": d.get("patient_id", patient_id), "preferred_channel": d.get("preferred_channel"),
            "preferred_language": d.get("preferred_language"), "phone_masked": mask_phone(d.get("phone")),
            "email_masked": mask_email(d.get("email")),
            "notifications_consent": bool(d.get("notifications_consent"))}


SPECS = [(ToolSpec(name="get_patient_contact", roles=["patient", "receptionist"], endpoint="pt8",
                   patient_arg="patient_id", description="Minimal contact preferences for confirmations"),
          get_patient_contact)]
