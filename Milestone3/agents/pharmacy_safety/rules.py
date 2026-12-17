"""Deterministic code of AG-005: allergy rule, merge/sort, template text (06 5.5)."""
from __future__ import annotations

SEV = {"MAJOR": 0, "MODERATE": 1, "MINOR": 2}
TYPE_ORDER = {"ALLERGY": 0, "INTERACTION": 1, "DOSE_HIGH": 2, "DOSE_LOW": 3, "STOCK": 4}
CROSS = {("PENICILLIN", "CEPHALOSPORIN"), ("CEPHALOSPORIN", "PENICILLIN")}
ALLERGY_KB = "kb-di-006"


def _w(type_, sev, drug, other, code, src, origin):
    return {"type": type_, "severity": sev, "drug_id": drug, "other_drug_id": other, "code": code,
            "source_id": src, "origin": origin}


def allergy_warnings(items: list[dict], allergies: list[dict]) -> list[dict]:
    """ACTIVE allergy class == item drug_class -> MAJOR ALLERGY_CLASS; PENICILLIN<->CEPHALOSPORIN -> MODERATE."""
    classes = {str(a.get("drug_class") or "").upper() for a in allergies
               if str(a.get("status", "active")).lower() == "active" and a.get("drug_class")}
    out = []
    for it in items:
        c = str(it.get("drug_class") or "").upper()
        if not c:
            continue
        if c in classes:
            out.append(_w("ALLERGY", "MAJOR", it["drug_id"], None, "ALLERGY_CLASS", ALLERGY_KB, "agent"))
        elif any((c, a) in CROSS for a in classes):
            out.append(_w("ALLERGY", "MODERATE", it["drug_id"], None, "ALLERGY_CROSS_REACTIVITY", ALLERGY_KB, "agent"))
    return out


def merge_warnings(pharmacy: list[dict], extra: list[dict]) -> list[dict]:
    """Pharmacy warnings win on duplicate (type, drug_id, other_drug_id); never removed or downgraded."""
    merged, keys = [], set()
    for w in pharmacy:
        k = (w["type"], w["drug_id"], w.get("other_drug_id"))
        keys.add(k)
        merged.append({**w, "origin": "pharmacy"})
    for w in extra:
        k = (w["type"], w["drug_id"], w.get("other_drug_id"))
        if k not in keys:
            keys.add(k)
            merged.append({**w, "origin": "agent"})
    merged.sort(key=lambda w: (SEV[w["severity"]], TYPE_ORDER[w["type"]], w["drug_id"], w.get("other_drug_id") or ""))
    for i, w in enumerate(merged, 1):
        w["warning_id"] = f"W{i}"
    return merged


def template_text(w: dict, names: dict[str, str]) -> str:
    other = f" with {names.get(w['other_drug_id'], w['other_drug_id'])}" if w.get("other_drug_id") else ""
    see = f" See {w['source_id']}." if w.get("source_id") else ""
    return (f"{w['type']} warning ({w['severity']}) for {names.get(w['drug_id'], w['drug_id'])}{other}: "
            f"{w['code']}.{see}")[:300]
