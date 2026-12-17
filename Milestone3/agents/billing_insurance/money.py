"""Money helpers (06 5.6): integer minor units (paise), display `INR 12,345.50`."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any


def to_minor(x: Any) -> int:
    """int -> already minor units (05 `*_minor`); str/float/Decimal -> decimal major units (02) converted to paise."""
    if isinstance(x, bool):
        raise ValueError("bool is not money")
    if isinstance(x, int):
        return x
    return int((Decimal(str(x).replace(",", "")) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def get_minor(d: dict, key: str) -> int | None:
    """Field `<key>_minor` (int, 05) or `<key>` (decimal string / number in major units, 02); None when absent."""
    if d.get(f"{key}_minor") is not None:
        return to_minor(int(d[f"{key}_minor"]))
    v = d.get(key)
    if v is None:
        return None
    return int(v) * 100 if isinstance(v, int) and not isinstance(v, bool) else to_minor(v)


def fmt(minor: int) -> str:
    sign = "-" if minor < 0 else ""
    m = abs(int(minor))
    return f"{sign}INR {m // 100:,}.{m % 100:02d}"
