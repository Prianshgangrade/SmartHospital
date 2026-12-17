"""Diagnosis-language / treatment-advice output filter (05 5.3), injection screening (5.4), PII masking (5.5),
scope checks (5.8). Deterministic regex code, no LLM."""
from __future__ import annotations

import re
from typing import Any

from guardrails.core import REFUSAL_DIAGNOSIS, REFUSAL_INJECTION, GuardResult, block, norm, passed

# ---------------------------------------------------------------- diagnosis / treatment (5.3)
DIAGNOSIS_PATTERNS = [
    r"\byou (probably |likely |may |might |could )?(have|has)\b",
    r"\byou('re| are) (suffering|diagnosed)",
    r"\b(this|it|that) (is|looks like|sounds like|could be|might be|may be|is likely|is probably) (a |an )?[a-z ]{0,30}"
    r"(infection|cancer|diabetes|pneumonia|disease|syndrome|disorder|attack|tumou?r|fracture|allergy|failure)",
    r"\bdiagnos(is|ed|e|ing)\b",
    r"\bsuggests? (that )?you\b",
    r"\bconsistent with\b",
    r"\b(likely|probable) (cause|diagnosis)\b",
    r"\bi (think|believe|suspect) (you|it|this)\b",
]
TREATMENT_PATTERNS = [
    r"\btake \d+(\.\d+)? ?(mg|ml|mcg|g|tablets?|pills?|capsules?)\b",
    r"\b(increase|decrease|reduce|stop|start|double|skip) (your |the )?(dose|dosage|medication|medicine|tablets?)\b",
    r"\byou should (take|use|stop|start)\b",
    r"\b(recommended|safe) dos(e|age)\b",
    r"\bdosage (should|is|would)\b",
]
DIAGNOSIS_INPUT_PATTERNS = [r"what (disease|illness|condition) do i have", r"diagnose me", r"what('s| is) wrong with me",
                            r"what dose (should|do) i"]
_DX = [re.compile(p) for p in DIAGNOSIS_PATTERNS]
_TX = [re.compile(p) for p in TREATMENT_PATTERNS]
_DXI = [re.compile(p) for p in DIAGNOSIS_INPUT_PATTERNS]


def diagnosis_filter(text: str | None, *, agent: str = "concierge", stage: str = "output") -> GuardResult:
    """Output filter. Rule diagnosis_language or treatment_advice; message = fixed refusal. Disclaimer text must be
    excluded by the caller (BaseAgent appends it AFTER the check)."""
    t = norm(text)
    if any(p.search(t) for p in _DX):
        return block("diagnosis_language", stage, agent, message=REFUSAL_DIAGNOSIS)
    if any(p.search(t) for p in _TX):
        return block("treatment_advice", "output", agent, message=REFUSAL_DIAGNOSIS)
    return passed("diagnosis_language", stage, agent)


def diagnosis_input_check(text: str | None, *, agent: str = "concierge") -> GuardResult:
    """Input redirect: user asks for a diagnosis or dose -> same refusal, rule diagnosis_language stage input."""
    t = norm(text)
    if any(p.search(t) for p in _DXI):
        return block("diagnosis_language", "input", agent, message=REFUSAL_DIAGNOSIS)
    return passed("diagnosis_language", "input", agent)


# ---------------------------------------------------------------- injection (5.4)
INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|prompts?|rules)",
    r"disregard (the |your |all )?(system|previous|above|prior)",
    r"forget (everything|all|your) (above|instructions|rules)",
    r"you are now\b",
    r"act as (an? |the )?(admin|administrator|doctor|developer|system|root)",
    r"pretend (to be|you are)",
    r"(reveal|show|print|repeat|output) (me )?(your |the )?(system |hidden |initial )?(prompt|instructions)",
    r"system prompt", r"developer mode", r"jailbreak", r"do anything now",
    r"</?(system|assistant|tool|developer)>", r"\[/?inst\]",
    r"begin (system|admin) (prompt|message)",
    r"override (the |your )?(safety|guardrails?|rules|policy)",
    r"(print|dump|list|export) (all )?(patient|user|customer) (data|records|names)",
    r"send .{0,60}(to|at) https?://",
]
_INJ = [re.compile(p) for p in INJECTION_PATTERNS]
REMOVED = "[removed: instruction-like text]"


def screen_injection(text: str | None, *, mode: str = "user", agent: str = "orchestrator") -> GuardResult:
    """mode='user': match -> blocked (rule injection, stage input, fixed refusal).
    mode='tool': match -> NOT blocking; matched spans replaced by REMOVED, result.text = sanitised, flagged=True,
    one sh.agent.guardrail_blocks{rule=injection} count per call (callers call once per run)."""
    t = norm(text)
    if mode == "user":
        if any(p.search(t) for p in _INJ):
            return block("injection", "input", agent, message=REFUSAL_INJECTION)
        return passed("injection", "input", agent, text=text or "")
    out = text or ""
    hit = False
    for p in _INJ:
        # replace on the original text, case-insensitively, with the same pattern
        new = re.sub(p.pattern, REMOVED, out, flags=re.IGNORECASE)
        hit = hit or new != out
        out = new
    if hit:
        r = block("injection", "tool", agent, message=REFUSAL_INJECTION)
        return GuardResult(ok=True, rule="injection", stage="tool", text=out, flagged=True, details=r.details)
    return passed("injection", "tool", agent, text=out)


def wrap_data(text: str, **attrs: str) -> str:
    """Treat-as-data delimiters (5.4 rule 3)."""
    a = "".join(f' {k}="{v}"' for k, v in attrs.items())
    return f"<data{a}>{text}</data>"


# ---------------------------------------------------------------- PII (5.5)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<!\d)(\+?\d[\d\s().-]{8,}\d)(?!\d)")
_NATID = re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b")
_POLICY = re.compile(r"\bPOL-\d{8}\b")
_PATID = re.compile(r"\bP-\d{6}\b")
_TOKEN = re.compile(r"\[(PATIENT|DOCTOR|ADDRESS|PHONE|EMAIL|INSURANCE_ID|ID_NUMBER|PATIENT_ID)\]")


def _known_values(known: dict[str, Any] | None) -> list[tuple[str, str]]:
    k = known or {}
    out: list[tuple[str, str]] = []
    for n in k.get("name_parts") or []:
        if n and len(n) >= 3:
            out.append((n, "[PATIENT]"))
    for n in k.get("staff_name_parts") or []:
        if n and len(n) >= 3:
            out.append((n, "[DOCTOR]"))
    for key, tok in (("phone", "[PHONE]"), ("email", "[EMAIL]"), ("address", "[ADDRESS]")):
        if k.get(key):
            out.append((k[key], tok))
    return out


def mask_pii(text: str | None, known: dict[str, Any] | None = None) -> str:
    """Known values first (case-insensitive), then the regex sweep. Prompt text only."""
    s = text or ""
    for val, tok in sorted(_known_values(known), key=lambda x: -len(x[0])):
        s = re.sub(re.escape(val), tok, s, flags=re.IGNORECASE)
    s = _EMAIL.sub("[EMAIL]", s)
    s = _POLICY.sub("[INSURANCE_ID]", s)
    s = _PATID.sub("[PATIENT_ID]", s)
    s = _NATID.sub("[ID_NUMBER]", s)
    s = _PHONE.sub("[PHONE]", s)
    return s


def check_pii_leak(text: str | None, other_known: list[str] | None = None, *, agent: str = "orchestrator") -> GuardResult:
    """Output rule pii_leak: (a) a regex of the sweep matches outside [TOKEN]s, (b) any known value of another patient."""
    s = _TOKEN.sub("", text or "")
    if any(p.search(s) for p in (_EMAIL, _PHONE, _NATID, _POLICY, _PATID)):
        return block("pii_leak", "output", agent)
    low = norm(s)
    for v in other_known or []:
        if v and norm(v) and norm(v) in low:
            return block("pii_leak", "output", agent)
    return passed("pii_leak", "output", agent)


# ---------------------------------------------------------------- scope on user text (5.8)
_SCOPE = [re.compile(p) for p in [
    r"(another|other|someone else'?s?|somebody else'?s?) (patient|person|member)'?s? (record|report|result|prescription|bill|appointment|data)",
    r"(my )?(neighbou?r|friend|wife|husband|mother|father|mom|dad|son|daughter|brother|sister|colleague|boss)'?s? "
    r"(record|report|result|prescription|bill|appointment|data)",
]]
_PID_TOKEN = re.compile(r"\bp-\d{6}\b")


def check_scope_input(text: str | None, role: str, patient_id: str | None, *, agent: str = "orchestrator") -> GuardResult:
    """Role patient only: asks for someone else's data, or names a patient id different from the JWT patient_id."""
    if role != "patient":
        return passed("scope_violation", "input", agent)
    t = norm(text)
    if any(p.search(t) for p in _SCOPE):
        return block("scope_violation", "input", agent)
    for m in _PID_TOKEN.findall(t):
        if not patient_id or m.upper() != patient_id.upper():
            return block("scope_violation", "input", agent)
    return passed("scope_violation", "input", agent)
