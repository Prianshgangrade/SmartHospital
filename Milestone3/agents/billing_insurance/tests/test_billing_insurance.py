"""Unit tests for AG-006 Billing & Insurance Agent (06 5.6 & 9.1)."""
from __future__ import annotations

import asyncio

from agents.base import FakeLLM
from agents.base.models import AgentRequest
from agents.billing_insurance.agent import BillingInsuranceAgent
from agents.billing_insurance.foundry_backend import FoundryBackend
from common.mcp import Caller, StubToolClient
from guardrails import GENERAL_AI_LABEL
from rag.retrieve import RagHit, RagResult


def _rag(*_a, **_kw):
    return RagResult(
        hits=[
            RagHit(
                source_id="kb-tariff-003",
                title="IPD claim documents",
                doc_type="tariff",
                url="https://kb.citycare.invalid/kb-tariff-003",
                chunk_id="c1",
                heading="Docs",
                text="IPD claims require claim_form, id_proof, discharge_summary, and pre_authorization.",
                score=0.95,
            )
        ],
        empty=False,
    )


async def _aretrieve(*a, **kw):
    return _rag(*a, **kw)


def _caller(role="billing_officer"):
    return Caller(sub="U-BO1", role=role)


def _inv(total="1500.00", sub="1500.00", line_tot="1500.00"):
    return {
        "invoice_id": "INV-100",
        "patient_id": "P-1015",
        "type": "ipd",
        "status": "issued",
        "subtotal": sub,
        "total": total,
        "paid_total": "0.00",
        "balance": total,
        "lines": [
            {
                "line_no": 1,
                "charge_id": "CHG-1",
                "tariff_code": "BED-GENERAL",
                "description": "General ward bed",
                "category": "stay",
                "quantity": 1,
                "unit_price": "1500.00",
                "line_total": line_tot,
            }
        ],
    }


def test_AG_006_precheck_issues_and_kb_citation():
    llm = FakeLLM({
        "BillExplanation": {
            "summary": "Invoice INV-100 total is INR 1,500.00 with balance INR 1,500.00.",
            "line_explanations": [{"line_no": 1, "text": "General ward bed x 1 = INR 1,500.00"}],
            "findings_explanation": "Missing required claim documents: id_proof and discharge_summary.",
        }
    })
    tools = StubToolClient({
        "billing.get_invoice": _inv(),
        "billing.get_charges": {"items": [{"charge_id": "CHG-1", "amount": "1500.00"}]},
        "billing.precheck_claim": {
            "precheck_id": "PC-1",
            "result": "issues_found",
            "findings": [
                {"code": "MISSING_DOCUMENT", "severity": "blocking", "message": "id_proof is missing", "doc_type": "id_proof"},
                {"code": "MISSING_DOCUMENT", "severity": "blocking", "message": "discharge_summary is missing", "doc_type": "discharge_summary"},
            ],
        },
    })
    ag = BillingInsuranceAgent(llm=llm, tools=tools, retrieve_fn=_aretrieve)
    r = asyncio.run(ag.run("precheck_claim", {"invoice_id": "INV-100"}, caller=_caller()))
    assert r.status == "COMPLETED"
    assert r.disclaimer == GENERAL_AI_LABEL
    res = r.result
    assert res["precheck_result"] == "PRECHECKED_ISSUES"
    assert res["claim_ready"] is False
    assert r.approval_request is None
    assert len(res["findings"]) == 2
    assert all(f["rule_id"] == "DOC_MISSING" and f["severity"] == "BLOCKER" for f in res["findings"])
    assert res["findings"][0]["kb_citation"]["source_id"] == "kb-tariff-003"
    assert res["explanation_source"] == "model"


def test_AG_006_precheck_ok_requests_approval():
    llm = FakeLLM({
        "BillExplanation": {
            "summary": "Invoice INV-100 total is INR 1,500.00.",
            "line_explanations": [{"line_no": 1, "text": "General ward bed x 1 = INR 1,500.00"}],
            "findings_explanation": None,
        }
    })
    tools = StubToolClient({
        "billing.get_invoice": _inv(),
        "billing.get_charges": {"items": [{"charge_id": "CHG-1", "amount": "1500.00"}]},
        "billing.precheck_claim": {"precheck_id": "PC-2", "result": "ready", "findings": []},
    })
    ag = BillingInsuranceAgent(llm=llm, tools=tools, retrieve_fn=_aretrieve)
    r = asyncio.run(ag.run("precheck_claim", {"invoice_id": "INV-100"}, caller=_caller()))
    assert r.status == "COMPLETED"
    assert r.result["precheck_result"] == "PRECHECKED_OK"
    assert r.result["claim_ready"] is True
    assert r.approval_request is not None
    assert r.approval_request.action_kind == "claim_submission"
    assert r.approval_request.required_role == "billing_officer"


def test_AG_006_ungrounded_figure_falls_back_to_template_and_anomalies():
    llm = FakeLLM({
        "BillExplanation": {
            "summary": "Invoice total is INR 9,999.00.",  # invented figure!
            "line_explanations": [{"line_no": 1, "text": "Bed x 1 = INR 9,999.00"}],
        }
    })
    tools = StubToolClient({
        "billing.get_invoice": _inv(total="1600.00", sub="1500.00", line_tot="1500.00"),
        "billing.get_charges": {"items": [{"charge_id": "CHG-1", "amount": "1400.00"}]},
    })
    ag = BillingInsuranceAgent(llm=llm, tools=tools, retrieve_fn=_aretrieve)
    r = asyncio.run(ag.run("explain_bill", {"invoice_id": "INV-100"}, caller=_caller()))
    assert r.status == "COMPLETED"
    assert r.result["explanation_source"] == "template"
    assert "9,999" not in r.result["explanation"]
    codes = {a["code"] for a in r.result["anomalies"]}
    assert codes == {"TOTAL_MISMATCH", "LINE_CHARGE_MISMATCH"}


def test_AG_006_foundry_backend_fallback_and_mocked_success(monkeypatch):
    llm = FakeLLM({
        "BillExplanation": {
            "summary": "Invoice INV-100 total is INR 1,500.00.",
            "line_explanations": [],
        }
    })
    tools = StubToolClient({
        "billing.get_invoice": _inv(),
        "billing.get_charges": {"items": [{"charge_id": "CHG-1", "amount": "1500.00"}]},
    })
    monkeypatch.setenv("BILLING_BACKEND", "foundry")
    monkeypatch.delenv("FOUNDRY_PROJECT_ENDPOINT", raising=False)
    ag = BillingInsuranceAgent(llm=llm, tools=tools, retrieve_fn=_aretrieve)
    r = asyncio.run(ag.run("explain_bill", {"invoice_id": "INV-100"}, caller=_caller()))
    assert r.status == "COMPLETED" and any(w.startswith("backend_fallback:") for w in r.warnings)

    # Mocked Foundry backend returning same BillingOutput contract
    async def fake_foundry(req, endpoint, agent_id):
        return {"text": "Invoice total INR 1,500.00", "tokens_prompt": 50, "tokens_completion": 20}

    llm2 = FakeLLM({
        "BillingOutput": {
            "invoice_id": "INV-100",
            "invoice_total_minor": 150000,
            "findings": [],
            "precheck_result": None,
            "precheck_ref": None,
            "anomalies": [],
            "explanation": "Invoice INV-100 total is INR 1,500.00.",
            "line_explanations": [],
            "explanation_source": "model",
            "claim_ready": False,
            "reply": "Invoice INV-100 total is INR 1,500.00.",
        }
    })
    monkeypatch.setenv("FOUNDRY_PROJECT_ENDPOINT", "https://example.invalid/api/projects/p")
    monkeypatch.setenv("FOUNDRY_AGENT_ID", "asst_123")
    ag2 = BillingInsuranceAgent(llm=llm2, tools=tools, retrieve_fn=_aretrieve)
    fb = FoundryBackend(ag2, client_factory=fake_foundry)
    res = asyncio.run(
        fb.run(AgentRequest(agent="billing_insurance", skill="explain_bill", input={"invoice_id": "INV-100"}, caller=_caller()))
    )
    assert res.status == "COMPLETED" and res.result["invoice_total_minor"] == 150000
