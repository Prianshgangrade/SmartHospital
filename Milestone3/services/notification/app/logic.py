"""Pure rules for notification (05 4.3, 02 section 10)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

PH_RE = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
ALLOWED_PLACEHOLDERS = frozenset(
    ["name", "date", "time", "appointment_id", "alert_id", "order_id", "test_code", "direction", "result_ref", "invoice_id", "payment_id", "admission_id", "ward_type", "drug_id", "current_stock", "reorder_level", "explanation", "instructions", "task_id", "link"])
KIND_BY_OFFSET = {1440: "reminder_24h", 120: "reminder_2h"}
BACKOFF_S = (60, 300)


def placeholders(*texts: str | None) -> list[str]:
    out: list[str] = []
    for t in texts:
        for m in PH_RE.findall(t or ""):
            if m not in out:
                out.append(m)
    return out


def missing_placeholders(names: list[str], params: dict) -> list[str]:
    return [n for n in names if n not in params]


def render(text: str | None, params: dict) -> str | None:
    if text is None:
        return None
    return PH_RE.sub(lambda m: str(params.get(m.group(1), "")), text)


def unknown_placeholders(*texts: str | None) -> list[str]:
    return [p for p in placeholders(*texts) if p not in ALLOWED_PLACEHOLDERS]


def backoff_seconds(attempts_done: int) -> int:
    return BACKOFF_S[min(max(attempts_done, 1), len(BACKOFF_S)) - 1]


def mock_provider_ok(channel: str, address: str) -> bool:
    """Mock providers (05 4.3): sms fails on phone ending 0000; email fails on @fail.example."""
    if channel == "sms":
        return not address.endswith("0000")
    return not address.lower().endswith("@fail.example")


def pick_channel(requested: str, template_channel: str, preferred: str | None, phone: str | None,
                 email: str | None) -> tuple[str | None, str | None]:
    """Returns (channel, address) or (None, None) when no contact exists."""
    want = requested if requested in ("sms", "email") else (
        template_channel if template_channel in ("sms", "email") else (preferred or "email"))
    other = "email" if want == "sms" else "sms"
    addr = {"sms": phone, "email": email}
    if addr[want]:
        return want, addr[want]
    if addr[other]:
        return other, addr[other]
    return None, None


def reminder_rows(slot_start: datetime, occurred_at: datetime, offsets_min: list[int]) -> list[tuple[str, datetime]]:
    """(kind, send_at) for each offset whose send_at is still in the future of the booking event."""
    rows = []
    for off in offsets_min:
        kind = KIND_BY_OFFSET.get(off)
        send_at = slot_start - timedelta(minutes=off)
        if kind and send_at > occurred_at:
            rows.append((kind, send_at))
    return rows
