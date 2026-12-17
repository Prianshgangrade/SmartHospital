"""AG-001 Concierge Agent (06 5.1): book / reschedule / cancel by chat and hospital FAQ via RAG.
Fixed pipelines: the LLM only extracts preferences (slot_preference) or phrases a FAQ answer; code picks the tools.
Write tools (book_appointment, reschedule, cancel) are reachable ONLY through `_write()`, which calls
guardrails.require_confirmation first (user reply must be an affirmative to a stored, quoted proposal)."""
from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml

import guardrails as gr
from agents.base import BaseAgent, SkillOutput, SkillSpec
from agents.base.models import AgentRequest, Citation, Source
from agents.concierge.models import (
    DEPARTMENTS,
    AppointmentBrief,
    BookInput,
    CancelInput,
    ConciergeOutput,
    ConciergeState,
    FaqAnswer,
    FaqInput,
    FaqOutput,
    PendingConfirmation,
    RescheduleInput,
    SlotOption,
    SlotPreference,
)
from common import config
from common.errors import AppError
from common.mcp.types import Caller

AGENT = "concierge"
PROMPT_DIR = Path(__file__).parent / "prompts"
NEGATIVE = re.compile(r"^\s*(no|nope|don't|do not|cancel that)\b", re.IGNORECASE)
ORDINALS = {"first": 0, "1st": 0, "one": 0, "1": 0, "second": 1, "2nd": 1, "two": 1, "2": 1}
MSG_HELPDESK = "I could not complete the booking right now. Please try again or contact the help desk."
MSG_DECLINED = ("No problem, nothing has been booked. Tell me another day or department if you want me to look "
                "again.")
MSG_NEED_PATIENT = "Which patient is this for? Please give the patient id."
MSG_LIMIT = "This appointment has already been rescheduled the maximum number of times. Please call the help desk."
MSG_TOO_LATE = "This appointment can no longer be cancelled online. Please call the help desk."


def load_step(version: str, skill: str, step: str) -> dict:
    data = yaml.safe_load((PROMPT_DIR / f"{AGENT}_{version}.yaml").read_text(encoding="utf-8"))
    return data["skills"][skill]["steps"][step]


def _version() -> str:
    return str(config.get("ACTIVE_PROMPT_VERSION", "v1") or "v1")


def tz() -> ZoneInfo | timezone:
    try:
        return ZoneInfo(str(config.get("HOSPITAL_TZ", "Asia/Kolkata")))
    except Exception:  # noqa: BLE001
        return timezone(timedelta(hours=5, minutes=30))


def _local(dt: datetime) -> datetime:
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(tz())


def fmt_when(dt: datetime) -> str:
    d = _local(dt)
    return f"{d.strftime('%a %d %b %Y')} at {d.strftime('%H:%M')}"


def resolve_selection(text: str, options: list[Any]) -> int | None:
    """first/1/1st/one/'option 1' -> 0, second/2/... -> 1; one option + affirmative -> 0; ambiguous -> None."""
    if len(options) == 1 and gr.is_affirmative(text):
        return 0
    words = re.findall(r"[a-z0-9]+", text.lower())
    picks = {ORDINALS[w] for w in words if w in ORDINALS and ORDINALS[w] < len(options)}
    return picks.pop() if len(picks) == 1 else None


def _fail(res) -> AppError:
    e = res.error
    return AppError(e.message if e else "tool failed", code=e.code if e else "INTERNAL_ERROR")


def _items(data: Any) -> list[dict]:
    return (data.get("items") or []) if isinstance(data, dict) else (data or [])


def _brief(a: dict) -> AppointmentBrief:
    return AppointmentBrief.model_validate({k: a.get(k) for k in ("appointment_id", "doctor_name", "department_id",
                                                                   "slot_start")})


def _opt_dict(o: SlotOption) -> dict:
    return {"slot_id": o.slot_id, "doctor_name": o.doctor_name, "department_name": o.department_name,
            "start": o.start.isoformat()}


def _state(ctx) -> ConciergeState:
    try:
        return ConciergeState.model_validate(ctx.request.state or {})
    except Exception:  # noqa: BLE001
        return ConciergeState()


def _out(ctx, skill: str, state: ConciergeState | None, out: ConciergeOutput, warnings: list[str] | None = None,
         ) -> SkillOutput:
    keep = state is not None and out.phase in ("ask_info", "propose", "no_slots") or (
        state is not None and out.phase == "ask_info")
    st = None
    if state is not None and out.phase in ("ask_info", "propose", "no_slots", "no_appointment"):
        state.skill = skill  # type: ignore[assignment]
        state.phase = "confirm" if out.phase == "propose" else "collect"
        state.pending_confirmation = out.pending_confirmation
        st = state.model_dump(mode="json")
    _ = keep
    return SkillOutput(result=out.model_dump(mode="json"), reply=out.reply, state=st, warnings=warnings or [])


# ------------------------------------------------------------------ patient id
def _patient(ctx, inp) -> str | None:
    c = ctx.caller
    if c.role == "patient":
        if inp.patient_id and inp.patient_id != c.patient_id:
            gr.block("scope_violation", "tool", AGENT).raise_if_blocked()
        return c.patient_id
    return inp.patient_id


# ------------------------------------------------------------------ slot proposal
async def _preference(ctx, text: str, state: ConciergeState, today: date) -> ConciergeState:
    step = load_step(_version(), "slot_preference", "slot_preference")
    hist = "\n".join(f"{t.role}: {ctx.mask(t.text)}" for t in ctx.request.history[-6:])
    user = step["user"].format_map({"today": today.isoformat(), "history": hist, "message": ctx.mask(text)})
    pref = await ctx.structured(SlotPreference, system=step["system"], user=user, max_tokens=step["max_tokens"])
    d = pref.date
    if d is not None and not (today <= d <= today + timedelta(days=30)):
        d = None
    state.department = pref.department_code or state.department
    state.date = d or state.date
    state.part_of_day = pref.part_of_day or state.part_of_day
    state.doctor_hint = pref.doctor_hint or state.doctor_hint
    state.reason = pref.reason or state.reason
    return state


async def _search(ctx, patient_id: str, department: str, state: ConciergeState, today: date) -> list[SlotOption]:
    args: dict[str, Any] = {"department": department, "limit": 50}
    if state.date:
        args["date"] = state.date.isoformat()
    else:
        args["from_date"] = today.isoformat()
        args["to_date"] = (today + timedelta(days=6)).isoformat()
    res = await ctx.tool("appointment", "search_slots", args)
    if not res.ok:
        raise _fail(res)
    opts = [SlotOption.model_validate(x) for x in _items(res.data)]
    pod = state.part_of_day
    if pod in ("morning", "afternoon"):
        opts = [o for o in opts if (_local(o.start).hour < 12) == (pod == "morning")]
    opts.sort(key=lambda o: (o.start, o.doctor_id or ""))
    return opts[:2]


def _question(options: list[SlotOption], current: AppointmentBrief | None, dep_name: str) -> str:
    n = len(options)
    items = "; ".join(f"{i}) Dr. {o.doctor_name}, {fmt_when(o.start)} ({o.department_name or dep_name})"
                      for i, o in enumerate(options, 1))
    head = ""
    if current and current.slot_start:
        head = f"Your current appointment is on {fmt_when(current.slot_start)}. "
    if n == 1:
        return f"{head}I found 1 slot with {dep_name}: {items}. Shall I book it? Reply yes to confirm."
    return (f"{head}I found {n} slots with {dep_name}: {items}. Which one should I book? "
            f'Reply with the number and "yes" to confirm.')


async def _propose(ctx, skill: str, inp, patient_id: str, state: ConciergeState, department: str, dep_name: str,
                   today: date, prefix: str = "", current: AppointmentBrief | None = None) -> SkillOutput:
    options = await _search(ctx, patient_id, department, state, today)
    if not options:
        return _out(ctx, skill, state, ConciergeOutput(
            reply=prefix + f"I could not find a free slot with {dep_name} for that time. "
            "Would you like another day or a different department?", phase="no_slots"))
    state.options = options
    q = prefix + _question(options, current, dep_name)
    kind = "booking" if skill == "book" else "reschedule"
    first = options[0]
    summary = f"{_local(first.start).strftime('%Y-%m-%d %H:%M')} {first.department_name or dep_name}"
    pc = PendingConfirmation(kind=kind, summary=summary, slot_id=first.slot_id,
                             appointment_id=current.appointment_id if current else None,
                             options=[_opt_dict(o) for o in options], quoted_ok=True)
    return _out(ctx, skill, state, ConciergeOutput(reply=q, phase="propose", options=options, pending_confirmation=pc))


# ------------------------------------------------------------------ the only way to a write tool
async def _write(ctx, tool: str, args: dict, user_text: str, pending: PendingConfirmation | None):
    """require_confirmation first (stored proposal + affirmative user reply), then the tool."""
    ok = pending is not None and pending.quoted_ok
    gr.require_confirmation(AGENT, tool, True if ok else False, user_reply=user_text).raise_if_blocked()
    return await ctx.tool("appointment", tool, {**args, "confirmed": True}, user_reply=user_text)


# ------------------------------------------------------------------ appointment choice (reschedule / cancel)
async def _choose_appointment(ctx, inp, patient_id: str, state: ConciergeState):
    """-> (AppointmentBrief | None, SkillOutput | None). The second value is the reply when no choice is made yet."""
    aid = inp.appointment_id or state.appointment_id
    appts = state.appointments
    if not aid:
        if appts:
            i = resolve_selection(inp.message, appts)
            if i is not None:
                return appts[i], None
        res = await ctx.tool("appointment", "list_appointments", {"patient_id": patient_id, "status": "BOOKED",
                                                                  "upcoming_only": True})
        if not res.ok:
            raise _fail(res)
        appts = [_brief(a) for a in _items(res.data)][:5]
        if not appts:
            return None, _out(ctx, ctx.request.skill, None, ConciergeOutput(
                reply="I could not find an upcoming appointment for you.", phase="no_appointment"))
        if len(appts) == 1:
            return appts[0], None
        state.appointments = appts
        lines = "; ".join(f"{i}) {fmt_when(a.slot_start) if a.slot_start else 'unknown time'}"
                          for i, a in enumerate(appts, 1))
        return None, _out(ctx, ctx.request.skill, state, ConciergeOutput(
            reply=f"You have {len(appts)} upcoming appointments: {lines}. Which one do you mean?",
            phase="ask_info"))
    known = next((a for a in appts if a.appointment_id == aid), None)
    if known:
        return known, None
    res = await ctx.tool("appointment", "list_appointments", {"patient_id": patient_id, "status": "BOOKED",
                                                              "upcoming_only": False})
    if not res.ok:
        raise _fail(res)
    hit = next((a for a in _items(res.data) if a.get("appointment_id") == aid), None)
    if not hit:
        return None, _out(ctx, ctx.request.skill, None, ConciergeOutput(
            reply="I could not find that appointment.", phase="no_appointment"))
    return _brief(hit), None


# ------------------------------------------------------------------ confirmation turn
async def _confirm_turn(ctx, skill: str, inp, patient_id: str, state: ConciergeState, today: date) -> SkillOutput:
    pc = state.pending_confirmation
    assert pc is not None
    text = inp.message
    if NEGATIVE.match(text):
        return SkillOutput(result=ConciergeOutput(reply=MSG_DECLINED, phase="declined").model_dump(mode="json"),
                           reply=MSG_DECLINED)
    if not gr.is_affirmative(text):
        return _out(ctx, skill, state, ConciergeOutput(
            reply="I have not booked anything yet. " + ("Please reply yes to confirm, or no to stop." if pc.kind == "cancel"
                                                       else 'Please reply with the number and "yes" to confirm.'),
            phase="propose", options=state.options or None, pending_confirmation=pc))
    if pc.kind == "cancel":
        res = await _write(ctx, "cancel", {"patient_id": patient_id, "appointment_id": pc.appointment_id,
                                           "reason": "PATIENT_REQUEST"}, text, pc)
        if res.ok:
            appt = (res.data or {}).get("appointment")
            return SkillOutput(result=ConciergeOutput(reply="Your appointment has been cancelled.", phase="confirmed",
                                                      appointment=appt).model_dump(mode="json"),
                               reply="Your appointment has been cancelled.")
        if res.error and res.error.details and res.error.details.get("rule") == "cancel_too_late":
            return _failed(MSG_TOO_LATE, "cancel", res.error.code)
        return _failed("I could not cancel the appointment right now. Please try again or contact the help desk.",
                       "cancel", res.error.code if res.error else "INTERNAL_ERROR")
    opts = state.options or [SlotOption.model_validate(o) for o in pc.options if o.get("start")]
    idx = resolve_selection(text, opts)
    if idx is None:
        if len(opts) > 1:
            return _out(ctx, skill, state, ConciergeOutput(
                reply='Which one should I book? Reply with the number and "yes" to confirm.', phase="propose",
                options=opts, pending_confirmation=pc))
        idx = 0
    chosen = opts[idx]
    if pc.kind == "booking":
        tool, args = "book_appointment", {"patient_id": patient_id, "slot_id": chosen.slot_id, "reason": state.reason}
    else:
        tool, args = "reschedule", {"patient_id": patient_id, "appointment_id": pc.appointment_id,
                                    "new_slot_id": chosen.slot_id}
    res = await _write(ctx, tool, args, text, pc)
    if res.ok:
        return await _success(ctx, skill, patient_id, chosen, res.data, pc.kind)
    err = res.error
    code, det = (err.code, err.details or {}) if err else ("INTERNAL_ERROR", {})
    if code in ("SLOT_NOT_AVAILABLE", "DB_CONFLICT"):
        st = ConciergeState(department=state.department, date=state.date, part_of_day=state.part_of_day,
                            reason=state.reason, appointment_id=pc.appointment_id)
        dep = chosen.department_id or state.department
        if dep:
            cur = AppointmentBrief(appointment_id=pc.appointment_id) if pc.appointment_id else None
            return await _propose(ctx, skill, inp, patient_id, st, dep, chosen.department_name or str(dep), today,
                                  prefix="That slot was just taken. ", current=cur)
    if code == "RULE_VIOLATION" and det.get("rule") == "reschedule_limit":
        return _failed(MSG_LIMIT, tool, code)
    return _failed(MSG_HELPDESK, tool, code)


def _failed(reply: str, tool: str, code: str) -> SkillOutput:
    return SkillOutput(result=ConciergeOutput(reply=reply, phase="failed").model_dump(mode="json"), reply=reply,
                       warnings=[f"tool_error:{tool}:{code}"])


async def _success(ctx, skill: str, patient_id: str, chosen: SlotOption, appt: Any, kind: str) -> SkillOutput:
    warnings: list[str] = []
    channel: str | None = None
    if kind == "booking":
        pref = ctx.request.preferences
        if pref and pref.reminder_channel:
            channel = pref.reminder_channel
        else:
            c = await ctx.tool("patient_lite", "get_patient_contact", {"patient_id": patient_id})
            if c.ok and (c.data or {}).get("notifications_consent"):
                channel = (c.data or {}).get("preferred_channel")
            elif not c.ok:
                warnings.append(f"tool_error:get_patient_contact:{c.error.code if c.error else 'UNKNOWN'}")
    when = fmt_when(chosen.start)
    dname = chosen.department_name or ""
    if kind == "booking":
        reply = f"Your appointment is confirmed: Dr. {chosen.doctor_name}, {dname}, {when}."
        if channel:
            reply += f" A reminder will be sent by {channel}."
    else:
        reply = f"Your appointment has been moved: Dr. {chosen.doctor_name}, {dname}, {when}."
    out = ConciergeOutput(reply=reply, phase="confirmed", appointment=appt if isinstance(appt, dict) else None,
                          reminder_channel=channel if channel in ("sms", "email") else None)  # type: ignore[arg-type]
    return SkillOutput(result=out.model_dump(mode="json"), reply=reply, warnings=warnings)


# ------------------------------------------------------------------ handlers
async def converse(ctx, inp) -> SkillOutput:
    skill = ctx.request.skill
    today = ctx.request.today
    patient_id = _patient(ctx, inp)
    if not patient_id:
        return SkillOutput(result=ConciergeOutput(reply=MSG_NEED_PATIENT, phase="need_patient").model_dump(mode="json"),
                           reply=MSG_NEED_PATIENT)
    state = _state(ctx)
    pc = state.pending_confirmation
    want = {"book": "booking", "reschedule": "reschedule", "cancel": "cancel"}[skill]
    if pc is not None and pc.kind == want:
        return await _confirm_turn(ctx, skill, inp, patient_id, state, today)
    if gr.is_affirmative(inp.message):
        # "yes" with no stored proposal: counted as a blocked write, nothing is called
        gr.require_confirmation(AGENT, {"book": "book_appointment"}.get(skill, skill), False)
    if skill == "book":
        state = await _preference(ctx, inp.message, state, today)
        if not state.department:
            names = ", ".join(DEPARTMENTS.values())
            return _out(ctx, skill, state, ConciergeOutput(
                reply=f"Which department would you like to see? We have: {names}.", phase="ask_info"))
        return await _propose(ctx, skill, inp, patient_id, state, state.department, DEPARTMENTS[state.department],
                              today)
    appt, ask = await _choose_appointment(ctx, inp, patient_id, state)
    if ask is not None:
        return ask
    assert appt is not None
    state.appointment_id = appt.appointment_id
    state.appointments = []
    if skill == "cancel":
        when = fmt_when(appt.slot_start) if appt.slot_start else "the scheduled time"
        who = f"with Dr. {appt.doctor_name}, " if appt.doctor_name else ""
        q = f"Do you want to cancel your appointment {who}on {when}? Reply yes to confirm."
        pcn = PendingConfirmation(kind="cancel", summary=when, appointment_id=appt.appointment_id, quoted_ok=True)
        return _out(ctx, skill, state, ConciergeOutput(reply=q, phase="propose", pending_confirmation=pcn))
    # reschedule: department of the appointment; preference only for date / part of day
    state = await _preference(ctx, inp.message, state, today)
    dep_id = appt.department_id
    if not dep_id:
        return _failed(MSG_HELPDESK, "reschedule", "NOT_FOUND")
    return await _propose(ctx, skill, inp, patient_id, state, dep_id, "the same department", today, current=appt)


async def faq(ctx, inp: FaqInput) -> SkillOutput:
    from rag.retrieve import aretrieve, render_hit
    fn = ctx.retrieve_fn or aretrieve
    res = await fn(ctx.mask(inp.message), None, {"doc_types": ["faq", "visit", "tariff"]}, agent=AGENT)
    ctx.usage.rag_calls += 1
    nokb = FaqOutput(reply=gr.NO_KB_ANSWER, answerable=False)
    if res.empty or not res.hits:
        return SkillOutput(result=nokb.model_dump(mode="json"), reply=gr.NO_KB_ANSWER)
    step = load_step(_version(), "faq", "faq_answer")
    chunks = "\n".join(render_hit(h) for h in res.hits)
    user = step["user"].format_map({"question": ctx.mask(inp.message), "chunks": chunks})
    ans = await ctx.structured(FaqAnswer, system=step["system"], user=user, max_tokens=step["max_tokens"])
    retrieved = {h.source_id for h in res.hits}
    used = [s for s in ans.used_source_ids if s in retrieved]
    if not ans.answerable or not used or not ans.answer.strip():
        return SkillOutput(result=nokb.model_dump(mode="json"), reply=gr.NO_KB_ANSWER)
    from rag.retrieve import citations_from
    cits = citations_from(res.hits, used)
    ctx.known_refs.update(retrieved)
    out = FaqOutput(reply=ans.answer, answerable=True, citations=[c.model_dump() for c in cits])
    return SkillOutput(result=out.model_dump(mode="json"), reply=ans.answer, require_citation=True,
                       citations=[Citation(source_id=c.source_id, title=c.title, url=c.url) for c in cits],
                       sources=[Source(kind="kb", id=c.source_id, title=c.title, url=c.url) for c in cits])


class ConciergeAgent(BaseAgent):
    agent = AGENT

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        for sk, model in (("book", BookInput), ("reschedule", RescheduleInput), ("cancel", CancelInput)):
            self.register(SkillSpec(sk, model, converse, user_text=lambda i: i.message, max_tokens=300))
        self.register(SkillSpec("faq", FaqInput, faq, user_text=lambda i: i.message, max_tokens=700))


async def run(skill: str, input: dict, *, request: AgentRequest | None = None, caller: Caller | None = None,
              agent: ConciergeAgent | None = None, **kw: Any) -> dict:
    """Module-level entry used by the orchestrator in-process client (D10): returns AgentResult.model_dump()."""
    ag = agent or ConciergeAgent(**kw)
    res = await (ag.run(request) if request else ag.run(skill, input, caller=caller))
    return res.model_dump(mode="json")
