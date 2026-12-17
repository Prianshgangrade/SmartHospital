"""Pure functions: weekly availability validation, slot generation, local-day to UTC ranges (02 section 3, 05 4.1)."""
from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from common import config

HHMM = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def tz() -> ZoneInfo:
    return ZoneInfo(config.get("HOSPITAL_TZ", "Asia/Kolkata"))


def now_utc() -> datetime:
    """Naive UTC now (db convention)."""
    return datetime.now(UTC).replace(tzinfo=None)


def hm_to_min(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def validate_windows(windows: list[dict]) -> str | None:
    """Returns an error message or None. Windows: {weekday 0..6, start HH:MM, end HH:MM}; no overlap, start<end."""
    by_day: dict[int, list[tuple[int, int]]] = {}
    for w in windows:
        if not (HHMM.match(w["start"]) and HHMM.match(w["end"])):
            return "time must be HH:MM"
        s, e = hm_to_min(w["start"]), hm_to_min(w["end"])
        if s >= e:
            return "start must be before end"
        by_day.setdefault(w["weekday"], []).append((s, e))
    for ws in by_day.values():
        ws.sort()
        for a, b in zip(ws, ws[1:]):
            if b[0] < a[1]:
                return "windows overlap"
    return None


def local_to_utc(d: date, hhmm_min: int) -> datetime:
    local = datetime.combine(d, time(0, 0), tzinfo=tz()) + timedelta(minutes=hhmm_min)
    return local.astimezone(UTC).replace(tzinfo=None)


def generate_for_date(d: date, windows: list[dict], slot_minutes: int) -> list[tuple[datetime, datetime]]:
    """Slots (naive UTC start, end) for local date d from the weekly windows (weekday Mon=0)."""
    out: list[tuple[datetime, datetime]] = []
    for w in windows:
        if w["weekday"] != d.weekday():
            continue
        t, end = hm_to_min(w["start"]), hm_to_min(w["end"])
        while t + slot_minutes <= end:
            out.append((local_to_utc(d, t), local_to_utc(d, t + slot_minutes)))
            t += slot_minutes
    return out


def day_range_utc(d1: date, d2: date | None = None) -> tuple[datetime, datetime]:
    """[start of local d1, start of local day after d2) as naive UTC."""
    d2 = d2 or d1
    return local_to_utc(d1, 0), local_to_utc(d2 + timedelta(days=1), 0)


def iso(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def parse_event_ts(s: str) -> datetime:
    s = s.rstrip("Z")
    fmt = "%Y-%m-%dT%H:%M:%S.%f" if "." in s else "%Y-%m-%dT%H:%M:%S"
    return datetime.strptime(s, fmt)


def make_code(name: str, taken: set[str]) -> str:
    base = re.sub(r"[^A-Z0-9]", "", name.upper())[:8] or "DEPT"
    code, n = base, 1
    while code in taken:
        n += 1
        code = f"{base[:8 - len(str(n))]}{n}"
    return code
