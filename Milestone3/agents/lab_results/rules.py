"""Deterministic lab flagging, 05 4.6 exactly (no LLM)."""
import math


def flag(value: float, low: float | None, high: float | None, crit_low: float | None = None,
         crit_high: float | None = None) -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError("value must be a finite number")
    if crit_low is not None and value <= crit_low:
        return "CRITICAL_LOW"
    if crit_high is not None and value >= crit_high:
        return "CRITICAL_HIGH"
    if low is not None and value < low:
        return "LOW"
    if high is not None and value > high:
        return "HIGH"
    return "NORMAL"


def is_critical(f: str) -> bool:
    return f in ("CRITICAL_LOW", "CRITICAL_HIGH")
