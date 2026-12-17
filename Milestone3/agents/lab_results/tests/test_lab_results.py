import asyncio

import pytest

from agents.base import FakeLLM
from agents.lab_results import LabResultsAgent, rules
from common.errors import GuardrailBlocked
from common.mcp import Caller, StubToolClient, ToolError, ToolResult
from rag.retrieve import RagHit, RagResult

DOC = Caller(sub="U-doc", role="doctor", doctor_id="D-1", token="t")
SVC = Caller(sub="orchestrator", role="service", scopes=["lab:results:read"], token="t")


def line(code, name, value, unit, lo, hi, clo, chi, flag):
    return {"test_code": code, "name": name, "value": value, "unit": unit, "ref_low": lo, "ref_high": hi,
            "critical_low": clo, "critical_high": chi, "flag": flag, "abnormal": flag != "normal"}


K = line("K", "Potassium", 6.8, "mmol/L", 3.5, 5.1, 2.5, 6.5, "critical_high")
HGB = line("HGB", "Hemoglobin", 10.5, "g/dL", 12.0, 17.0, 7.0, 20.0, "low")
WBC = line("WBC", "White cell count", 6.0, "10^3/uL", 4.0, 11.0, 2.0, 30.0, "normal")
RANGES = {"K": K, "HGB": HGB, "WBC": WBC}


def stubs(order, lines, **extra):
    s = {"lab.get_result": {"order_id": order, "patient_id": "P-1", "doctor_id": "D-1", "results": lines},
         "lab.get_reference_range": lambda a: RANGES[a["test_code"]],
         "lab.save_explanation_draft": {"order_id": order, "status": "EXPLANATION_DRAFTED"},
         "lab.notify_doctor": {"notification_id": "NTF-1", "status": "delivered", "already_sent": False}}
    s.update(extra)
    return s


def retrieve_fn(hits):
    async def fn(query, k, flt, agent=None):
        assert "6.8" not in query and "10.5" not in query  # names only, never values
        return RagResult(hits=hits, empty=not hits)
    return fn


KB = RagHit(source_id="kb-lab-005", title="How to explain lab results", doc_type="lab", url="kb://kb-lab-005",
            chunk_id="c1", text="Say higher or lower than the usual range.", score=0.9)


def good(order, code, text):
    return {"statements": [{"text": text, "source_refs": [{"type": "result", "id": f"{order}:{code}"},
                                                         {"type": "kb", "id": "kb-lab-005"}]}]}


def run(skill, inp, llm, tools, caller=DOC, hits=(KB,), **kw):
    a = LabResultsAgent(llm=llm, tools=tools, retrieve_fn=retrieve_fn(list(hits)))
    return asyncio.run(a.run(skill, inp, caller=caller, **kw))


def test_flag_boundaries():
    f = rules.flag
    assert f(3.5, 3.5, 5.1, 2.5, 6.5) == "NORMAL" and f(5.1, 3.5, 5.1, 2.5, 6.5) == "NORMAL"
    assert f(3.4, 3.5, 5.1, 2.5, 6.5) == "LOW" and f(5.2, 3.5, 5.1, 2.5, 6.5) == "HIGH"
    assert f(2.5, 3.5, 5.1, 2.5, 6.5) == "CRITICAL_LOW" and f(6.5, 3.5, 5.1, 2.5, 6.5) == "CRITICAL_HIGH"
    assert f(0.9, 0.6, 1.3, None, 4.0) == "NORMAL" and f(4.0, 0.6, 1.3, None, 4.0) == "CRITICAL_HIGH"


def test_review_flags_and_draft_only_never_released():
    tools = StubToolClient(stubs("LO-1", [K, HGB, WBC]))
    llm = FakeLLM({"ExplanationStatements": {"statements": [
        {"text": "Your potassium is 6.8 mmol/L, higher than the usual range; your doctor has been contacted.",
         "source_refs": [{"type": "result", "id": "LO-1:K"}]},
        {"text": "Your hemoglobin is 10.5 g/dL, lower than the usual range.",
         "source_refs": [{"type": "result", "id": "LO-1:HGB"}, {"type": "kb", "id": "kb-lab-005"}]}]}})
    r = run("review_result", {"order_id": "LO-1"}, llm, tools)
    assert r.status == "COMPLETED", r.error or r.block
    o = r.result
    assert [(a["test_code"], a["flag"]) for a in o["abnormal"]] == [("K", "CRITICAL_HIGH"), ("HGB", "LOW")]
    assert o["critical_count"] == 1 and o["explanation_status"] == "EXPLANATION_DRAFTED" and r.warnings == []
    assert o["explanation_text"].endswith("Your doctor will discuss these results with you.")
    assert r.reply == "2 abnormal result(s), 1 critical. Patient explanation drafted; please review and release it in your approval queue."
    names = [c[1] for c in tools.calls]
    assert names[-1] == "save_explanation_draft" and names.count("save_explanation_draft") == 1
    assert r.approval_request.action_kind == "lab_explanation_release" and r.approval_request.required_role == "doctor"
    assert r.approval_request.draft_ref == "LO-1"
    # the agent has no way to release: only the 4 allow-listed lab tools, and a release tool is refused
    assert {c[1] for c in tools.calls} <= {"get_result", "get_reference_range", "save_explanation_draft", "notify_doctor"}
    with pytest.raises(GuardrailBlocked):
        asyncio.run(tools.call("lab", "release_explanation", {"order_id": "LO-1"}, caller=DOC, agent="lab_results",
                               correlation_id="c"))
    assert [c.source_id for c in r.citations] == ["kb-lab-005"] and r.ai_generated


def test_normal_panel_no_llm_and_ungrounded_blocked():
    llm = FakeLLM()
    r = run("review_result", {"order_id": "LO-2"}, llm, StubToolClient(stubs("LO-2", [WBC])))
    assert r.status == "COMPLETED" and r.result["abnormal"] == [] and llm.calls == []
    assert "within the usual ranges" in r.result["explanation_text"]
    tools = StubToolClient(stubs("LO-3", [HGB]))
    llm = FakeLLM({"ExplanationStatements": {"statements": [
        {"text": "Your hemoglobin is lower than the usual range.", "source_refs": [{"type": "result", "id": "LO-9:X"}]}]}})
    r = run("review_result", {"order_id": "LO-3"}, llm, tools)
    assert r.status == "BLOCKED" and r.block.rule == "ungrounded" and len(llm.calls) == 2
    assert "save_explanation_draft" not in [c[1] for c in tools.calls]
    llm = FakeLLM({"ExplanationStatements": {"statements": [
        {"text": "You probably have anaemia.", "source_refs": [{"type": "result", "id": "LO-3:HGB"}]}]}})
    r = run("review_result", {"order_id": "LO-3"}, llm, StubToolClient(stubs("LO-3", [HGB])))
    assert r.status == "BLOCKED" and r.block.rule in ("diagnosis_language", "treatment_advice")


def test_critical_alert_notifies_first_before_any_llm():
    llm = FakeLLM({"ExplanationStatements": good("LO-1", "K", "Your potassium is 6.8 mmol/L, higher than the usual range.")})
    seen = {}

    def notify(args):
        seen["llm_calls_at_notify"] = len(llm.calls)
        seen["args"] = args
        return {"notification_id": "NTF-1", "status": "delivered", "already_sent": False}
    tools = StubToolClient(stubs("LO-1", [K], **{"lab.notify_doctor": notify}))
    inp = {"alert_id": "CA-1", "order_id": "LO-1", "test_code": "K", "direction": "high"}
    r = run("critical_alert", inp, llm, tools, caller=SVC, trigger="event")
    assert r.status == "COMPLETED" and r.result["notified"] is True and r.result["notification_id"] == "NTF-1"
    assert tools.calls[0][1] == "notify_doctor" and seen["llm_calls_at_notify"] == 0 and seen["args"] == {"alert_id": "CA-1"}
    assert len([c for c in tools.calls if c[1] == "notify_doctor"]) == 1
    assert r.result["review"]["critical_count"] == 1 and r.approval_request.action_kind == "lab_explanation_release"
    # replay -> already_sent surfaced, still one notify call per run
    t2 = StubToolClient(stubs("LO-1", [K], **{"lab.notify_doctor": {"notification_id": "NTF-1", "status": "delivered", "already_sent": True}}))
    r = run("critical_alert", inp, FakeLLM({"ExplanationStatements": good("LO-1", "K", "Your potassium is higher than the usual range.")}), t2, caller=SVC, trigger="event")
    assert r.result["already_sent"] is True
    # review failure is only a warning; the notification stays
    bad = FakeLLM({"ExplanationStatements": {"statements": [{"text": "Higher than usual.", "source_refs": [{"type": "result", "id": "NOPE"}]}]}})
    r = run("critical_alert", inp, bad, StubToolClient(stubs("LO-1", [K])), caller=SVC, trigger="event")
    assert r.status == "COMPLETED" and r.result["notified"] and r.result["review"] is None
    assert r.warnings == ["review_failed:ungrounded"] and r.approval_request is None


def test_critical_alert_already_acknowledged_and_tool_failure():
    ack = ToolResult(ok=False, error=ToolError(code="INVALID_STATE", message="x", status=409, details={"rule": "already_acknowledged"}))
    llm = FakeLLM()
    inp = {"alert_id": "CA-1", "order_id": "LO-1"}
    r = run("critical_alert", inp, llm, StubToolClient(stubs("LO-1", [K], **{"lab.notify_doctor": ack})), caller=SVC, trigger="event")
    assert r.status == "COMPLETED" and r.result["notified"] is False and r.reply == "The alert was already acknowledged."
    assert llm.calls == []
    down = ToolResult(ok=False, error=ToolError(code="DEP_UNAVAILABLE", message="x", status=503))
    r = run("critical_alert", inp, llm, StubToolClient(stubs("LO-1", [K], **{"lab.notify_doctor": down})), caller=SVC, trigger="event")
    assert r.status == "FAILED" and r.error["code"] == "DEP_UNAVAILABLE"
