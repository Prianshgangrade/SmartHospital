"""Pure lab domain rules: flagging, test groups, formatting."""
from __future__ import annotations

from datetime import datetime

from .catalogue import CATALOGUE

GROUPS = {row[0]: row[2] for row in CATALOGUE}
PRIORITY_RANK = {"stat": 0, "urgent": 1, "routine": 2}


def ts(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def flag(value: float, low, high, crit_low, crit_high) -> str:
    """05 4.6: critical thresholds inclusive; low/high inclusive-normal; None bound = no limit."""
    if crit_low is not None and value <= crit_low:
        return "critical_low"
    if crit_high is not None and value >= crit_high:
        return "critical_high"
    if low is not None and value < low:
        return "low"
    if high is not None and value > high:
        return "high"
    return "normal"


def is_critical(f: str) -> bool:
    return f in ("critical_low", "critical_high")


def direction(f: str) -> str:
    return "high" if f == "critical_high" else "low"


def test_group(tests: list[str]) -> str:
    groups = {GROUPS.get(t, "other") for t in tests}
    return groups.pop() if len(groups) == 1 else "mixed"


def ranges_consistent(cl, lo, hi, ch) -> bool:
    vals = [v for v in (cl, lo, hi, ch) if v is not None]
    return all(a <= b for a, b in zip(vals, vals[1:]))


def loads_tests(s: str) -> list[str]:
    import json
    return json.loads(s)
