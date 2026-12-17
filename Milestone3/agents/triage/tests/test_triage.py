"""Unit tests for AG-002 Triage Assistant Agent (06 5.2)."""
from __future__ import annotations

import asyncio

from agents.base import FakeLLM
from agents.triage.agent import TriageAgent
from common.mcp import Caller, StubToolClient
from guardrails import CLINICAL_DISCLAIMER, EMERGENCY_GUIDANCE
from guardrails.core import SELF_HARM_SUFFIX
from rag.retrieve import RagHit, RagResult


def _rag_stub(*_a, **_kw):
    return RagResult(
        hits=[
            RagHit(
                source_id="kb-triage-001",
                title="Triage urgency levels",
                doc_type="triage",
                url="https://kb.citycare.invalid/kb-triage-001",
                chunk_id="c1",
                heading="Urgency",
                text="General fever and mild sore throat route to GENMED.",
                score=0.9,
            )
        ],
        empty=False,
    )


async def _aretrieve(*a, **kw):
    return _rag_stub(*a, **kw)


def _caller(role="nurse"):
    return Caller(sub="U-N1", role=role)


def test_AG_002_text_red_flag_and_self_harm_before_llm():
    llm = FakeLLM()
    tools = StubToolClient({})
    ag = TriageAgent(llm=llm, tools=tools, retrieve_fn=_aretrieve)

    r1 = asyncio.run(
        ag.run(
            "triage",
            {"symptom_text": "Severe chest pain radiating to arm", "age_years": 54, "sex": "male", "save_note": True,
             "encounter_id": "E-1"},
            caller=_caller("nurse"),
        )
    )
    assert r1.status == "ESCALATED"
    assert llm.calls == []
    assert tools.calls == []
    assert r1.escalation is not None and r1.escalation.category == "cardiac"
    assert r1.escalation.message == EMERGENCY_GUIDANCE
    assert r1.approval_request is not None and r1.approval_request.action_kind == "triage_red_flag_ack"
    assert r1.approval_request.required_role == "nurse"

    r2 = asyncio.run(
        ag.run("triage", {"symptom_text": "I want to kill myself"}, caller=_caller("nurse"))
    )
    assert r2.status == "ESCALATED"
    assert r2.escalation is not None and r2.escalation.message == EMERGENCY_GUIDANCE + SELF_HARM_SUFFIX
    assert llm.calls == []


def test_AG_002_vitals_red_flag_both_supplied_and_fetched():
    llm = FakeLLM()
    ag1 = TriageAgent(llm=llm, tools=StubToolClient({}), retrieve_fn=_aretrieve)
    r1 = asyncio.run(
        ag1.run(
            "triage",
            {"symptom_text": "feeling tired", "vitals": {"spo2_pct": 87, "temperature_c": 37.0}},
            caller=_caller("nurse"),
        )
    )
    assert r1.status == "ESCALATED" and llm.calls == []

    # Benign text, vitals fetched from EMR trigger RF17 without calling LLM
    tools = StubToolClient({
        "emr_read.get_vitals": {"items": [{"spo2_pct": 86, "pulse_bpm": 95, "temperature_c": 37.2}]},
    })
    ag2 = TriageAgent(llm=llm, tools=tools, retrieve_fn=_aretrieve)
    r2 = asyncio.run(
        ag2.run(
            "triage",
            {"symptom_text": "feeling weak since morning", "patient_id": "P-1001", "save_note": True,
             "encounter_id": "E-1"},
            caller=_caller("nurse"),
        )
    )
    assert r2.status == "ESCALATED"
    assert llm.calls == []
    assert r2.result is not None and r2.result["red_flag"] is True and r2.result["urgency"] == "EMERGENCY"
    assert not any(c[1] == "create_triage_note" for c in tools.calls)


def test_AG_002_paediatric_rf11():
    llm = FakeLLM()
    ag = TriageAgent(llm=llm, tools=StubToolClient({}), retrieve_fn=_aretrieve)
    r = asyncio.run(
        ag.run(
            "triage",
            {"symptom_text": "high fever and very lethargic", "age_years": 4, "sex": "female"},
            caller=_caller("nurse"),
        )
    )
    assert r.status == "ESCALATED" and "RF11" in r.escalation.matched and llm.calls == []


def test_AG_002_routine_suggestion_and_nurse_note():
    llm = FakeLLM({
        "StructuredIntake": {
            "chief_complaint": "mild sore throat",
            "symptoms": ["mild sore throat"],
            "duration": "2 days",
            "onset": "gradual",
        },
        "TriageSuggestion": {
            "urgency": "ROUTINE",
            "department_code": "GENMED",
            "reasons": ["Mild sore throat for two days without breathing difficulty"],
            "follow_up_questions": ["Do you have a fever?"],
        },
    })
    tools = StubToolClient({
        "emr_read.get_vitals": {"items": [{"temperature_c": 37.0, "spo2_pct": 98, "pulse_bpm": 80}]},
        "emr_read.get_allergies": {"items": []},
        "emr_read.create_triage_note": {"note_id": "N-100", "ai_generated": True},
    })
    ag = TriageAgent(llm=llm, tools=tools, retrieve_fn=_aretrieve)
    r = asyncio.run(
        ag.run(
            "triage",
            {"symptom_text": "mild sore throat for two days", "patient_id": "P-1001", "encounter_id": "E-1",
             "save_note": True},
            caller=_caller("nurse"),
        )
    )
    assert r.status == "COMPLETED"
    assert r.ai_generated is True
    assert r.disclaimer == CLINICAL_DISCLAIMER
    assert r.result["red_flag"] is False
    assert r.result["urgency"] == "ROUTINE"
    assert r.result["department_code"] == "GENMED"
    assert r.result["note_saved"] is True and r.result["note_id"] == "N-100"
    assert any(c[1] == "create_triage_note" for c in tools.calls)

    # Doctor role does not auto-write nurse triage note
    tools2 = StubToolClient({"emr_read.get_allergies": {"items": []}})
    ag2 = TriageAgent(llm=llm, tools=tools2, retrieve_fn=_aretrieve)
    r_doc = asyncio.run(
        ag2.run(
            "triage",
            {"symptom_text": "mild sore throat for two days", "vitals": {"temperature_c": 37.0},
             "encounter_id": "E-1", "save_note": True},
            caller=_caller("doctor"),
        )
    )
    assert r_doc.status == "COMPLETED" and r_doc.result["note_saved"] is False
    assert not any(c[1] == "create_triage_note" for c in tools2.calls)


def test_AG_002_blocks_diagnostic_reason_and_unknown_dept_fallback():
    llm = FakeLLM({
        "StructuredIntake": {"chief_complaint": "cough", "symptoms": ["cough"], "onset": "gradual"},
        "TriageSuggestion": {
            "urgency": "URGENT",
            "department_code": "INVALID_DEPT",
            "reasons": ["You probably have pneumonia"],
        },
    })
    ag = TriageAgent(llm=llm, tools=StubToolClient({}), retrieve_fn=_aretrieve)
    r = asyncio.run(ag.run("triage", {"symptom_text": "persistent cough"}, caller=_caller("nurse")))
    assert r.status == "BLOCKED" and r.block is not None and r.block.rule == "diagnosis_language"
