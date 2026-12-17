"""Pure domain rules for pharmacy (05 sections 3.7 and 4.8)."""
from __future__ import annotations

SEV_ORDER = {"MAJOR": 0, "MODERATE": 1, "MINOR": 2}
CROSS = {("PENICILLIN", "CEPHALOSPORIN"), ("CEPHALOSPORIN", "PENICILLIN")}


def compute_warnings(items: list[dict], drugs: dict[str, dict], interactions: list[dict],
                     on_hand: dict[str, int], allergy_classes: list[str] | None = None,
                     current_meds: list[str] | None = None) -> list[dict]:
    """items: [{drug_id,dose_mg,frequency_per_day,quantity}]; drugs: id -> {allergy_classes,dose_min_mg,dose_max_mg,
    max_daily_mg,dose_source_id}; interactions: [{a,b,severity,source_id,code}]. Deterministic, sorted."""
    out: list[dict] = []
    allergy = set(allergy_classes or [])
    new_ids = [i["drug_id"] for i in items]
    for it in items:
        d = drugs.get(it["drug_id"])
        if not d:
            continue
        did = it["drug_id"]
        for c in d.get("allergy_classes", []):
            if c in allergy:
                out.append(_w("ALLERGY", "MAJOR", did, None, f"ALLERGY_{c}", "kb-di-006"))
            elif any((c, a) in CROSS for a in allergy):
                out.append(_w("ALLERGY", "MODERATE", did, None, f"CROSS_{c}", "kb-di-006"))
        dose, freq = float(it["dose_mg"]), int(it["frequency_per_day"])
        daily = dose * freq
        if dose > d["dose_max_mg"] or daily > d["max_daily_mg"]:
            sev = "MAJOR" if daily > 1.5 * d["max_daily_mg"] else "MODERATE"
            out.append(_w("DOSE_HIGH", sev, did, None, "DOSE_HIGH", d.get("dose_source_id")))
        if dose < d["dose_min_mg"]:
            out.append(_w("DOSE_LOW", "MINOR", did, None, "DOSE_LOW", d.get("dose_source_id")))
        if int(it["quantity"]) > on_hand.get(did, 0):
            out.append(_w("STOCK", "MODERATE", did, None, "STOCK_SHORT", None))
    universe = set(new_ids) | set(current_meds or [])
    seen = set()
    for x in interactions:
        a, b = x["a"], x["b"]
        if a in universe and b in universe and (a in new_ids or b in new_ids) and (a, b) not in seen:
            seen.add((a, b))
            out.append(_w("INTERACTION", x["severity"], a, b, x["code"], x["source_id"]))
    out.sort(key=lambda w: (SEV_ORDER[w["severity"]], w["type"], w["drug_id"]))
    return out


def _w(type_, sev, drug, other, code, src):
    return {"type": type_, "severity": sev, "drug_id": drug, "other_drug_id": other, "code": code, "source_id": src}


def has_major(warnings: list[dict]) -> bool:
    return any(w["severity"] == "MAJOR" for w in warnings)


def crossed_reorder(before: int, after: int, reorder_level: int) -> bool:
    """Edge-triggered: from above the level to at-or-below it."""
    return before > reorder_level and after <= reorder_level


def check_decision(decision: str, reason: str | None, warnings: list[dict]) -> str | None:
    """Returns an error message (RULE_VIOLATION) or None."""
    if decision in ("override", "reject"):
        if not reason or len(reason.strip()) < 10:
            return "reason of at least 10 characters is required"
    if decision == "approve" and has_major(warnings):
        return "major_warning_requires_override_or_reject"
    return None
