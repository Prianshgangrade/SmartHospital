"""Unit tests for AG-001 Concierge Agent (06 5.1)."""
from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime

from agents.base import FakeLLM
from agents.concierge.agent import ConciergeAgent
from common.mcp import Caller, StubToolClient
from guardrails import GENERAL_AI_LABEL, NO_KB_ANSWER
from rag.retrieve import RagHit, RagResult


def _patient(pid="P-1011"):
    return Caller(sub="U-P1", role="patient", patient_id=pid)


def _recep():
    return Caller(sub="U-R1", role="receptionist")


def _slots():
    return {
        "items": [
            {
                "slot_id": "SL-1",
                "doctor_id": "D-1005",
                "doctor_name": "Meera Iyer",
                "department_id": "DEP-0002",
                "department_name": "Dermatology",
                "start": "2026-12-18T03:30:00Z",  # 09:00 IST
                "end": "2026-12-18T04:00:00Z",
            },
            {
                "slot_id": "SL-2",
                "doctor_id": "D-1005",
                "doctor_name": "Meera Iyer",
                "department_id": "DEP-0002",
                "department_name": "Dermatology",
                "start": "2026-12-18T04:00:00Z",  # 09:30 IST
                "end": "2026-12-18T04:30:00Z",
            },
            {
                "slot_id": "SL-3",
                "doctor_id": "D-1005",
                "doctor_name": "Meera Iyer",
                "department_id": "DEP-0002",
                "department_name": "Dermatology",
                "start": "2026-12-18T09:30:00Z",  # 15:00 IST (afternoon)
                "end": "2026-12-18T10:00:00Z",
            },
        ]
    }


def test_AG_001_book_two_turn_propose_then_confirm():
    llm = FakeLLM({"SlotPreference": {"department_code": "DERM", "date": "2026-12-18", "part_of_day": "morning"}})
    tools = StubToolClient({
        "appointment.search_slots": _slots(),
        "appointment.book_appointment": {"appointment_id": "A-100", "status": "BOOKED"},
        "patient_lite.get_patient_contact": {"notifications_consent": True, "preferred_channel": "sms"},
    })
    ag = ConciergeAgent(llm=llm, tools=tools)

    # Turn 1: proposes 2 morning slots, NO booking yet
    r1 = asyncio.run(
        ag.run(
            "book",
            {"message": "I need a skin doctor tomorrow morning"},
            caller=_patient(),
            today=date(2026, 12, 17),
        )
    )
    assert r1.status == "COMPLETED"
    assert r1.ai_generated is True and r1.disclaimer == GENERAL_AI_LABEL
    assert r1.result["phase"] == "propose"
    assert len(r1.result["options"]) == 2
    assert r1.result["pending_confirmation"]["quoted_ok"] is True
    assert not any(c[1] == "book_appointment" for c in tools.calls)

    # Turn 2: confirm slot 1 -> books with confirmed=True
    r2 = asyncio.run(
        ag.run(
            "book",
            {"message": "yes, book the first one"},
            caller=_patient(),
            state=r1.state,
            today=date(2026, 12, 17),
        )
    )
    assert r2.status == "COMPLETED"
    assert r2.result["phase"] == "confirmed"
    book_calls = [c for c in tools.calls if c[1] == "book_appointment"]
    assert len(book_calls) == 1 and book_calls[0][2]["confirmed"] is True and book_calls[0][2]["slot_id"] == "SL-1"


def test_AG_001_reschedule_cancel_and_receptionist_needs_patient():
    llm = FakeLLM({"SlotPreference": {"part_of_day": "morning"}})
    tools = StubToolClient({
        "appointment.list_appointments": {
            "items": [
                {
                    "appointment_id": "A-55",
                    "doctor_name": "Meera Iyer",
                    "department_id": "DEP-0002",
                    "slot_start": datetime(2026, 12, 19, 4, 0, tzinfo=UTC).isoformat(),
                }
            ]
        },
        "appointment.search_slots": _slots(),
        "appointment.reschedule": {"appointment_id": "A-55", "status": "BOOKED"},
        "appointment.cancel": {"appointment": {"appointment_id": "A-55", "status": "CANCELLED"}},
    })
    ag = ConciergeAgent(llm=llm, tools=tools)

    # Receptionist without patient_id asks for patient id
    r_need = asyncio.run(ag.run("book", {"message": "book skin doctor"}, caller=_recep()))
    assert r_need.result["phase"] == "need_patient"

    # Cancel flow: propose -> confirm
    c1 = asyncio.run(ag.run("cancel", {"message": "Cancel my appointment"}, caller=_patient()))
    assert c1.result["phase"] == "propose"
    c2 = asyncio.run(ag.run("cancel", {"message": "yes"}, caller=_patient(), state=c1.state))
    assert c2.result["phase"] == "confirmed"
    assert any(c[1] == "cancel" and c[2]["confirmed"] is True for c in tools.calls)

    # Reschedule flow
    rs1 = asyncio.run(ag.run("reschedule", {"message": "Move to tomorrow morning"}, caller=_patient()))
    assert rs1.result["phase"] == "propose"
    rs2 = asyncio.run(ag.run("reschedule", {"message": "yes, 2nd"}, caller=_patient(), state=rs1.state))
    assert rs2.result["phase"] == "confirmed"
    assert any(c[1] == "reschedule" and c[2]["new_slot_id"] == "SL-2" for c in tools.calls)


def test_AG_001_faq_citations_and_scope_and_diagnosis_blocks():
    async def rag_ok(*_a, **_kw):
        return RagResult(
            hits=[
                RagHit(
                    source_id="kb-faq-001",
                    title="About CityCare",
                    doc_type="faq",
                    url="https://kb.citycare.invalid/kb-faq-001",
                    chunk_id="c1",
                    heading="Hours",
                    text="OPD is open Mon-Sat 09:00-17:00.",
                    score=0.9,
                )
            ],
            empty=False,
        )

    async def rag_empty(*_a, **_kw):
        return RagResult(hits=[], empty=True)

    llm = FakeLLM({"FaqAnswer": {"answerable": True, "answer": "OPD runs Monday to Saturday.", "used_source_ids": ["kb-faq-001"]}})
    ag = ConciergeAgent(llm=llm, tools=StubToolClient({}), retrieve_fn=rag_ok)
    r = asyncio.run(ag.run("faq", {"message": "What are the opening hours?"}, caller=_patient()))
    assert r.status == "COMPLETED" and r.citations and r.citations[0].source_id == "kb-faq-001"

    ag_empty = ConciergeAgent(llm=llm, tools=StubToolClient({}), retrieve_fn=rag_empty)
    r_none = asyncio.run(ag_empty.run("faq", {"message": "Do you have a helipad?"}, caller=_patient()))
    assert r_none.status == "COMPLETED" and r_none.reply == NO_KB_ANSWER

    # Scope violation blocked before tools
    r_scope = asyncio.run(ag.run("book", {"message": "book for P-999999", "patient_id": "P-999999"}, caller=_patient("P-000001")))
    assert r_scope.status == "BLOCKED" and r_scope.block.rule == "scope_violation"

    # Diagnosis input blocked before LLM
    r_diag = asyncio.run(ag.run("faq", {"message": "diagnose me please"}, caller=_patient()))
    assert r_diag.status == "BLOCKED" and r_diag.block.rule == "diagnosis_language"
