import asyncio

from agents.base import FakeLLM
from agents.clinical_docs import ClinicalDocsAgent
from common.mcp import Caller, StubToolClient

DOC = Caller(sub="U-doc", role="doctor", doctor_id="D-1", token="t")
ENC = {"encounter_id": "E-1", "patient_id": "P-1", "type": "ipd", "status": "closed", "chief_complaint": "fever",
       "allergies": [{"allergy_id": "AL-1", "substance": "penicillin", "reaction": "rash", "severity": "moderate", "status": "active"}],
       "diagnoses": [{"diagnosis_id": "DG-1", "code": "J18", "label": "Pneumonia", "type": "primary"}],
       "vitals": [{"vitals_id": "VT-1", "temperature_c": 38.2, "pulse_bpm": 96, "systolic_bp": 120, "diastolic_bp": 80,
                   "spo2_pct": 97, "respiratory_rate": 18}],
       "notes": [{"note_id": "N-1", "kind": "progress", "text": "Patient improving."}], "orders": [], "prescriptions": []}


def stubs(enc=ENC):
    return {"emr_read.get_encounter": enc, "emr_read.get_orders": {"items": [{"order_id": "LO-1", "tests": ["K"]}]},
            "emr_read.get_results": {"items": [{"order_id": "LO-1", "results": [
                {"test_code": "K", "value": 6.8, "unit": "mmol/L", "ref_low": 3.5, "ref_high": 5.1, "flag": "critical_high"}]}]},
            "emr_read.save_summary_draft": {"draft_id": "DRF-1", "status": "draft"}}


GOOD = {"statements": [
    {"text": "Allergy to penicillin (rash, moderate).", "source_refs": [{"type": "allergy", "id": "AL-1"}]},
    {"text": "Primary diagnosis J18 Pneumonia.", "source_refs": [{"type": "diagnosis", "id": "DG-1"}]},
    {"text": "Potassium was 6.8 mmol/L, flagged critical high.", "source_refs": [{"type": "result", "id": "LO-1:K"}]}]}
BAD = {"statements": [*GOOD["statements"][:2],
                      {"text": "Patient was given insulin.", "source_refs": [{"type": "prescription", "id": "RX-999"}]}]}


def run(skill, llm, tools, enc_id="E-1"):
    a = ClinicalDocsAgent(llm=llm, tools=tools)
    return asyncio.run(a.run(skill, {"encounter_id": enc_id}, caller=DOC))


def test_summary_every_statement_sourced_and_saved_as_draft_last():
    tools = StubToolClient(stubs())
    llm = FakeLLM({"SummaryStatements": GOOD})
    r = run("encounter_summary", llm, tools)
    assert r.status == "COMPLETED" and r.result["draft_id"] == "DRF-1" and r.result["record_count"] == 7
    assert all(s["source_refs"] for s in r.result["statements"])
    ids = {x["id"] for s in r.result["statements"] for x in s["source_refs"]}
    assert ids <= {"AL-1", "DG-1", "LO-1:K", "VT-1", "N-1", "E-1", "LO-1"}
    saves = [c for c in tools.calls if c[1] == "save_summary_draft"]
    assert len(saves) == 1 and tools.calls[-1][1] == "save_summary_draft" and saves[0][2]["status"] == "DRAFT"
    assert r.approval_request.action_kind == "encounter_summary" and r.approval_request.required_role == "doctor"
    assert r.approval_request.draft_ref == "DRF-1" and "6.8" in r.result["text"] and r.ai_generated


def test_ungrounded_statement_blocks_and_nothing_saved():
    tools = StubToolClient(stubs())
    llm = FakeLLM({"SummaryStatements": BAD})
    r = run("encounter_summary", llm, tools)
    assert r.status == "BLOCKED" and r.block.rule == "ungrounded"
    assert len(llm.calls) == 2 and "STRICT MODE" in llm.calls[1]["user"]
    assert not [c for c in tools.calls if c[1] == "save_summary_draft"]


def test_discharge_requires_inpatient_and_missing_encounter_fails():
    r = run("discharge_summary", FakeLLM({"SummaryStatements": GOOD}), StubToolClient(stubs({**ENC, "type": "opd"})))
    assert r.status == "COMPLETED" and r.result["draft_id"] is None and "not an inpatient stay" in r.reply
    r = run("discharge_summary", FakeLLM({"SummaryStatements": GOOD}), StubToolClient(stubs()))
    assert r.status == "COMPLETED" and r.approval_request.action_kind == "discharge_summary"
    r = run("encounter_summary", FakeLLM(), StubToolClient({}))
    assert r.status == "FAILED" and r.error["code"] == "NOT_FOUND"
