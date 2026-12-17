"""Pure domain rules for bed_ward."""
from __future__ import annotations

CANCEL_REASON_CODES = ("entered_in_error", "patient_declined", "other")


def occupancy_ratio(occupied: int, total: int) -> float:
    return round(occupied / total, 4) if total else 0.0


def reason_code(reason: str | None) -> str:
    return reason if reason in CANCEL_REASON_CODES else "other"


def build_stays(admitted_at, discharged_at, current_ward_id, current_ward_type, transfers, ward_types):
    """Stay segments (one per ward stay). transfers = [(at, from_ward_id, to_ward_id)] in time order;
    ward_types maps ward_id -> ward_type. Consecutive segments in the same ward are merged."""
    segs = []
    start = admitted_at
    ward = transfers[0][1] if transfers else current_ward_id
    for at, _f, to in transfers:
        segs.append((ward, start, at))
        ward, start = to, at
    segs.append((ward, start, discharged_at))
    merged: list[list] = []
    for w, f, t in segs:
        if merged and merged[-1][0] == w:
            merged[-1][2] = t
        else:
            merged.append([w, f, t])
    return [{"ward_id": w, "ward_type": ward_types.get(w, current_ward_type), "from": f, "to": t}
            for w, f, t in merged]


def can_cancel(status: str) -> bool:
    return status == "admitted"
