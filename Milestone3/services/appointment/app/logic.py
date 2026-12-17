"""Pure domain rules for the appointment service (05 sections 3.2, 3.3, 4.1, 4.4, 4.5). No I/O."""
from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from common import config

SLOT_MINUTES = 30
BOOKING_HORIZON_DAYS = 30
ACTIVE_STATUSES = ("booked", "checked_in", "in_consultation", "completed")


def tz() -> ZoneInfo:
    return ZoneInfo(config.get("HOSPITAL_TZ", "Asia/Kolkata"))


def slot_min_lead_min() -> int:
    return config.get_int("SLOT_MIN_LEAD_MIN", 15)


def reschedule_max() -> int:
    return config.get_int("RESCHEDULE_MAX", 3)


def waitlist_offer_min() -> int:
    return config.get_int("WAITLIST_OFFER_MIN", config.get_int("WAITING_OFFER_TTL_MIN", 30))


def no_show_grace_min() -> int:
    return config.get_int("NO_SHOW_GRACE_MIN", 30)


def parse_ts(value: str) -> datetime:
    """ISO-8601 (with Z or offset) -> naive UTC datetime."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def local_date(dt: datetime) -> date:
    """Naive UTC instant -> calendar date in HOSPITAL_TZ."""
    return dt.replace(tzinfo=UTC).astimezone(tz()).date()


def day_bounds_utc(d: date) -> tuple[datetime, datetime]:
    """Local calendar day -> [start, end) as naive UTC."""
    start = datetime(d.year, d.month, d.day, tzinfo=tz())
    end = start + timedelta(days=1)
    f = lambda x: x.astimezone(UTC).replace(tzinfo=None)  # noqa: E731
    return f(start), f(end)


def derive_channel(role: str, via_agent: str | None) -> str:
    """02/05 4.1 step 6: agent when X-Via-Agent present, reception for staff, else portal."""
    if via_agent:
        return "agent"
    return "portal" if role == "patient" else "reception"


def slot_bookable(start: datetime, now: datetime) -> bool:
    lead = timedelta(minutes=slot_min_lead_min())
    return now + lead <= start <= now + timedelta(days=BOOKING_HORIZON_DAYS)


def no_show_due(status: str, checked_in_at: datetime | None, slot_end: datetime | None, now: datetime) -> bool:
    return (status == "booked" and checked_in_at is None and slot_end is not None
            and now > slot_end + timedelta(minutes=no_show_grace_min()))


def entry_matches_slot(entry, department_id: str, doctor_id: str, slot_start: datetime, now: datetime) -> bool:
    """05 3.3: department matches, doctor null or equal, slot local date inside window, slot in future, offers < 3."""
    return (entry.status == "waiting" and entry.department_id == department_id
            and (entry.doctor_id is None or entry.doctor_id == doctor_id)
            and entry.earliest_date <= local_date(slot_start) <= entry.latest_date
            and slot_start > now and entry.offers_made < 3)


def percentile(values: list[float], p: float) -> float | None:
    """Nearest rank: sorted ascending, index ceil(p/100*n)-1."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(p / 100 * len(s)) - 1)]


def cancel_reason_code(role: str) -> str:
    return "patient_request"


def cancelled_by(role: str) -> str:
    return role if role in ("patient", "receptionist", "administrator") else "system"
