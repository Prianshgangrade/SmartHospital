"""appointment-mcp tools (06 2.2): search_slots->ap1, book_appointment->ap2, reschedule->ap5, cancel->ap6,
list_appointments->ap3. Write tools take `confirmed` (enforced by the server wrapper before the handler runs)."""
from datetime import UTC, date, datetime
from typing import Literal

from common.errors import AppError
from common.mcp import ToolSpec
from mcp_servers.backend import client, idem_key, rest

DEPT_ORDER = ["GENMED", "DERM", "CARD", "ORTHO", "PAED", "ENT", "GYN", "EMER"]
_dept_cache: dict[str, str] = {}


def _appt():
    return client("APPOINTMENT_URL", "http://localhost:8104", "appointment-service")


def _ds():
    return client("DOCTOR_STAFF_URL", "http://localhost:8103", "doctor-staff-service")


async def _department_id(caller, department: str) -> str:
    """A7: department may be a code (DERM) or an id (DEP-0002 / DEPT_DERM); codes are resolved via doctor-staff."""
    d = department.strip()
    code = d.upper().removeprefix("DEPT_")
    if code not in DEPT_ORDER:
        return d
    if not _dept_cache:
        try:
            res = await rest(_ds(), "GET", "/v1/departments", caller, params={"page_size": 50})
            for x in (res.get("items", []) if isinstance(res, dict) else res or []):
                if x.get("code"):
                    _dept_cache[x["code"]] = x["department_id"]
        except AppError:
            pass
    return _dept_cache.get(code) or f"DEP-{DEPT_ORDER.index(code) + 1:04d}"


def _page(d) -> dict:
    items = d.get("items", []) if isinstance(d, dict) else (d or [])
    return {"items": items, "total": d.get("total", len(items)) if isinstance(d, dict) else len(items)}


async def search_slots(caller, department: str | None = None, doctor_id: str | None = None, date: date | None = None,
                       from_date: date | None = None, to_date: date | None = None, limit: int = 20):
    if not (department or doctor_id):
        raise AppError("department or doctor_id is required", code="VALIDATION_ERROR")
    if not date and not (from_date and to_date):
        raise AppError("date or from_date/to_date is required", code="VALIDATION_ERROR")
    if not 1 <= limit <= 50:
        raise AppError("limit out of range", code="VALIDATION_ERROR")
    if from_date and to_date and (to_date - from_date).days > 14:
        raise AppError("range is at most 14 days", code="VALIDATION_ERROR")
    dep = await _department_id(caller, department) if department else None
    d = await rest(_appt(), "GET", "/v1/appointments/slots", caller,
                   params={"department_id": dep, "doctor_id": doctor_id, "date": date.isoformat() if date else None,
                           "from": None if date or not from_date else from_date.isoformat(),
                           "to": None if date or not to_date else to_date.isoformat(), "limit": limit})
    return _page(d)


async def book_appointment(caller, patient_id: str, slot_id: str, confirmed: bool, reason: str | None = None):
    if reason and len(reason) > 200:
        raise AppError("reason too long", code="VALIDATION_ERROR")
    body = {"patient_id": patient_id, "slot_id": slot_id, "reason": reason}
    return await rest(_appt(), "POST", "/v1/appointments", caller, body=body,
                      idem=idem_key("book_appointment", body))


async def reschedule(caller, patient_id: str, appointment_id: str, new_slot_id: str, confirmed: bool):
    return await rest(_appt(), "PUT", f"/v1/appointments/{appointment_id}", caller, body={"slot_id": new_slot_id},
                      idem=idem_key("reschedule", {"appointment_id": appointment_id, "new_slot_id": new_slot_id}))


async def cancel(caller, patient_id: str, appointment_id: str, confirmed: bool,
                 reason: Literal["PATIENT_REQUEST", "OTHER"] = "PATIENT_REQUEST"):
    d = await rest(_appt(), "POST", f"/v1/appointments/{appointment_id}/cancel", caller, body={"reason": reason},
                   idem=idem_key("cancel", {"appointment_id": appointment_id, "reason": reason}))
    appt = {k: v for k, v in (d or {}).items() if k != "waitlist_offer"}
    # the waitlist offer describes ANOTHER patient: only whether one was made leaves the server
    return {"appointment": appt, "waitlist_offer_made": bool((d or {}).get("waitlist_offer"))}


async def list_appointments(caller, patient_id: str,
                            status: Literal["BOOKED", "CHECKED_IN", "IN_CONSULTATION", "COMPLETED", "CANCELLED",
                                            "NO_SHOW"] | None = "BOOKED",
                            upcoming_only: bool = True, limit: int = 10):
    if not 1 <= limit <= 20:
        raise AppError("limit out of range", code="VALIDATION_ERROR")
    d = await rest(_appt(), "GET", "/v1/appointments", caller,
                   params={"patient_id": patient_id, "status": status.lower() if status else None, "page_size": 50})
    items = d.get("items", []) if isinstance(d, dict) else (d or [])
    if upcoming_only:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        items = [a for a in items if (a.get("slot_start") or "9999") >= now]
    items.sort(key=lambda a: a.get("slot_start") or "")
    return {"items": items[:limit], "total": len(items)}


SPECS = [
    (ToolSpec(name="search_slots", roles=["patient", "receptionist"], endpoint="ap1",
              description="Free slots of a department/doctor on a date or range"), search_slots),
    (ToolSpec(name="book_appointment", roles=["patient", "receptionist"], write=True, confirm=True, endpoint="ap2",
              patient_arg="patient_id", description="Book a free slot after explicit confirmation"), book_appointment),
    (ToolSpec(name="reschedule", roles=["patient", "receptionist"], write=True, confirm=True, endpoint="ap5",
              patient_arg="patient_id", description="Move a booked appointment to another free slot"), reschedule),
    (ToolSpec(name="cancel", roles=["patient", "receptionist"], write=True, confirm=True, endpoint="ap6",
              patient_arg="patient_id", description="Cancel a booked appointment"), cancel),
    (ToolSpec(name="list_appointments", roles=["patient", "receptionist"], endpoint="ap3", patient_arg="patient_id",
              description="Appointments of one patient"), list_appointments),
]
