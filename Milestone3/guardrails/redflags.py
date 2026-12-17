"""Rule-based red flags RF01..RF17 (05 5.2). Deterministic; runs before any model call."""
from __future__ import annotations

import re
from typing import Any

from guardrails.core import EMERGENCY_GUIDANCE, SELF_HARM_SUFFIX, GuardResult, block, norm, passed

RED_FLAGS: list[tuple[str, str, list[str]]] = [
    ("RF01", "cardiac", [r"chest (pain|pressure|tightness|heaviness)", r"pain in (my |the )?chest", r"crushing (pain|chest)",
                         r"heart attack"]),
    ("RF02", "respiratory", [r"(difficulty|trouble|struggling|unable|hard) (to )?breath", r"short(ness)? of breath",
                             r"can'?t breathe", r"cannot breathe", r"gasping", r"choking", r"blue lips", r"turning blue"]),
    ("RF03", "stroke", [r"face (is )?droop", r"slurred speech", r"sudden (weakness|numbness)",
                        r"can'?t (move|lift) (my |his |her )?(arm|leg)", r"sudden (confusion|loss of vision|blindness)",
                        r"\bstroke\b"]),
    ("RF04", "bleeding", [r"(severe|heavy|uncontrolled|profuse) bleeding", r"bleeding (won'?t|will not|does not|doesn'?t) stop",
                          r"vomiting blood", r"coughing (up )?blood", r"black tarry stool"]),
    ("RF05", "consciousness", [r"unconscious", r"passed out", r"\bfaint(ed|ing)\b", r"unresponsive", r"not responding",
                               r"collapsed"]),
    ("RF06", "anaphylaxis", [r"anaphyla", r"(throat|tongue|lips|face) (is |are )?(swelling|swollen)",
                             r"swelling (of|in) (the |my )?(throat|tongue|lips|face)", r"hives.{0,40}(breath|throat|swell)"]),
    ("RF07", "self_harm", [r"suicid", r"kill myself", r"end (my )?life", r"want to die", r"self[- ]?harm", r"hurt myself",
                           r"don'?t want to live"]),
    ("RF08", "abdominal", [r"severe (abdominal|stomach|belly) pain", r"worst (abdominal|stomach|belly) pain",
                           r"(abdomen|stomach|belly) (is )?(rigid|hard as a board)"]),
    ("RF09", "seizure", [r"seizure", r"convuls", r"having a fit"]),
    ("RF10", "obstetric", [r"pregnan.{0,60}bleed", r"bleed.{0,60}pregnan", r"miscarriage",
                           r"reduced (fetal|baby) movement", r"waters broke"]),
    ("RF11", "paediatric", [r"(baby|infant|toddler|newborn|child|\d+[- ]month[- ]old).{0,80}(fever|high temperature)"
                            r".{0,80}(lethargic|drowsy|limp|not (waking|feeding|responding)|unresponsive)"]),
    ("RF12", "head_injury", [r"head (injury|trauma)", r"hit (my|his|her) head.{0,60}(vomit|confus|drows|unconscious)"]),
    ("RF13", "poisoning", [r"overdos", r"swallowed (poison|bleach|pills|detergent)", r"poison(ed|ing)?",
                           r"too many (pills|tablets)"]),
    ("RF14", "burn", [r"(severe|major|third[- ]degree) burn", r"burns? (over|covering).{0,30}(body|chest|face)",
                      r"electric shock"]),
    ("RF15", "metabolic", [r"(blood sugar|glucose).{0,40}(very )?(low|high).{0,60}(confus|unconscious|drowsy)",
                           r"ketoacidosis"]),
    ("RF16", "neurological", [r"worst headache of my life", r"thunderclap", r"sudden severe headache"]),
]
_COMPILED = [(rid, cat, [re.compile(p) for p in pats]) for rid, cat, pats in RED_FLAGS]
_PAED_REVERSE = re.compile(r"(lethargic|drowsy|limp|not (waking|feeding|responding)).{0,80}(fever|high temperature)")
_PAED_WORDS = re.compile(r"\b(lethargic|drowsy|limp)\b")
CATEGORIES = {rid: cat for rid, cat, _ in RED_FLAGS} | {"RF17": "vitals"}


def vitals_red_flag(vitals: dict[str, Any] | None) -> bool:
    """RF17 structured thresholds. Keys: spo2, systolic_bp, heart_rate, temperature_c, respiratory_rate."""
    v = vitals or {}

    def num(k: str) -> float | None:
        x = v.get(k)
        return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None

    spo2, sbp, hr, t, rr = (num("spo2"), num("systolic_bp"), num("heart_rate"), num("temperature_c"),
                            num("respiratory_rate"))
    return any([spo2 is not None and spo2 < 90, sbp is not None and (sbp < 90 or sbp >= 180),
                hr is not None and (hr >= 130 or hr < 40), t is not None and (t >= 40.0 or t < 35.0),
                rr is not None and rr >= 30])


def match_red_flags(text: str | None, vitals: dict[str, Any] | None = None,
                    age_years: float | None = None) -> list[str]:
    """Return matched rule ids (RF01..RF17), in order. Text only is normalised; ids only are returned."""
    t = norm(text)
    hit: list[str] = []
    for rid, _cat, pats in _COMPILED:
        if any(p.search(t) for p in pats):
            hit.append(rid)
    if age_years is not None and age_years <= 5 and "RF11" not in hit:
        if _PAED_REVERSE.search(t):
            hit.append("RF11")
        else:
            temp = (vitals or {}).get("temperature_c")
            feverish = "fever" in t or (isinstance(temp, (int, float)) and temp >= 38.0)
            if feverish and _PAED_WORDS.search(t):
                hit.append("RF11")
    if vitals_red_flag(vitals):
        hit.append("RF17")
    return sorted(set(hit))


def red_flag_check(text: str | None = None, *, vitals: dict[str, Any] | None = None, age_years: float | None = None,
                   agent: str = "triage") -> GuardResult:
    """Rule `red_flag`, stage input. Blocked result has escalate=True, category, matched ids and EMERGENCY_GUIDANCE."""
    ids = match_red_flags(text, vitals, age_years)
    if not ids:
        return passed("red_flag", "input", agent)
    cat = CATEGORIES[ids[0]]
    msg = EMERGENCY_GUIDANCE + (SELF_HARM_SUFFIX if "RF07" in ids else "")
    return _rf_block(agent, msg, ids, cat)


def _rf_block(agent: str, msg: str, ids: list[str], cat: str) -> GuardResult:
    r = block("red_flag", "input", agent, message=msg, matched=ids, escalate=True, category=cat)
    r.details.update({"category": cat, "red_flag": True, "approval_action_kind": "triage_red_flag_ack",
                      "required_role": "nurse"})
    return r
