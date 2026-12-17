"""Deterministic surge rule (05 4.11, D48) and number grounding for the narrative. The model never decides surge."""
from __future__ import annotations

import re
from typing import Any

from agents.operations.models import Figure, Surge
from common import config


def _val(figures: list[Figure], key: str) -> dict:
    for f in figures:
        if f.key == key and isinstance(f.value, dict):
            return f.value
    return {}


def surge(figures: list[Figure]) -> Surge:
    occ = _val(figures, "occupancy")
    ratio = max(float(occ.get("overall_ratio") or 0), float(occ.get("max_ratio") or 0))
    p90 = float(_val(figures, "waiting_times").get("p90_wait_ms") or 0)
    reasons = []
    if ratio >= config.get_float("SURGE_OCCUPANCY_RATIO", 0.85):
        reasons.append("occupancy")
    if p90 > config.get_float("SURGE_WAIT_MS", 3600000):
        reasons.append("wait")
    return Surge(active=bool(reasons), reasons=reasons, occupancy_ratio=round(ratio, 4), p90_wait_ms=p90)


_NUM = re.compile(r"\d+(?:\.\d+)?")


def _leaves(v: Any, out: list[float]) -> None:
    if isinstance(v, bool):
        return
    if isinstance(v, (int, float)):
        out.append(float(v))
    elif isinstance(v, dict):
        for x in v.values():
            _leaves(x, out)
    elif isinstance(v, list):
        for x in v:
            _leaves(x, out)


def allowed_numbers(figures: list[Figure], sg: Surge | None = None) -> set[float]:
    """Every number a figure holds, its rounded forms, percentages (ratio*100) and ms->min conversions."""
    raw: list[float] = []
    for f in figures:
        _leaves(f.value, raw)
    if sg:
        raw += [sg.occupancy_ratio, sg.p90_wait_ms]
    out: set[float] = set()
    for v in raw:
        for x in (v, v * 100, v / 60000):
            for nd in (0, 1, 2):
                out.add(round(x, nd))
            out.add(x)
    return out


def numbers_grounded(text: str, allowed: set[float]) -> bool:
    for m in _NUM.findall(text or ""):
        x = float(m)
        if not any(abs(x - a) < 0.051 for a in allowed):
            return False
    return True
