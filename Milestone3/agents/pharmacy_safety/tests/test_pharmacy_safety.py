import asyncio

from agents.base import FakeLLM
from agents.pharmacy_safety.agent import PharmacySafetyAgent, load_step
from agents.pharmacy_safety.models import WarningTexts
from common.mcp import Caller, StubToolClient, ToolError, ToolResult
from rag.retrieve import RagHit, RagResult

RX = {"prescription_id": "RX-1", "patient_id": "P-1", "items": [
    {"drug_id": "DRG-AMOX", "drug_name": "Amoxicillin", "drug_class": "PENICILLIN", "dose_mg": 500,
     "frequency_per_day": 3, "quantity": 30, "on_hand": 100},
    {"drug_id": "DRG-OUT", "drug_name": "Outofstock", "drug_class": "other", "dose_mg": 10,
     "frequency_per_day": 1, "quantity": 20, "on_hand": 0}],
    "warnings": [{"type": "INTERACTION", "severity": "MAJOR", "drug_id": "DRG-AMOX", "other_drug_id": "DRG-OUT",
                  "code": "WARF_ASA", "source_id": "kb-di-001"}]}
ALLERGIES = {"items": [{"allergy_id": "AL-1", "substance": "Penicillin", "drug_class": "PENICILLIN", "status": "active"}]}


def rag(query, k, flt, agent=None):
    sid = flt["source_ids"][0]
    hit = RagHit(source_id=sid, title=f"KB {sid}", doc_type="di", url=f"https://kb.invalid/{sid}", chunk_id=sid + "#0",
                 text="Reference text.", score=0.9)
    return _ret(RagResult(hits=[hit], empty=False))


async def _ret(x):
    return x


def tools(rx=RX, allergies=ALLERGIES):
    return StubToolClient({"pharmacy.get_prescription": rx, "emr_read.get_allergies": allergies,
                           "pharmacy.check_stock": lambda a: {"drug_id": a["drug_id"], "sufficient": False}})


def llm_ok(model_cls, system, user):
    import json
    ws = json.loads(user.split("Warnings (JSON): ")[1].split("\nAllowed")[0])
    return WarningTexts(items=[{"warning_id": w["warning_id"], "explanation": f"{w['type']} noted.",
                                "source_refs": [{"type": "prescription", "id": "RX-1"}]} for w in ws])


def go(agent, rx_id="RX-1"):
    return asyncio.run(agent.run("check_prescription", {"prescription_id": rx_id},
                                 caller=Caller(sub="U-9", role="pharmacist", token="t")))


def test_check_prescription_warnings_citations_approval():
    a = PharmacySafetyAgent(llm=FakeLLM(llm_ok), tools=tools(), retrieve_fn=rag)
    r = go(a)
    assert r.status == "COMPLETED", r.error
    out = r.result
    w = out["warnings"]
    # acceptance 1: pharmacy warning present unchanged; ids W1.. in sort order (severity, type)
    inter = next(x for x in w if x["type"] == "INTERACTION")
    assert (inter["severity"], inter["drug_id"], inter["other_drug_id"], inter["code"], inter["source_id"], inter["origin"]) == \
        ("MAJOR", "DRG-AMOX", "DRG-OUT", "WARF_ASA", "kb-di-001", "pharmacy")
    assert [x["warning_id"] for x in w] == ["W1", "W2", "W3"]
    assert [x["type"] for x in w] == ["ALLERGY", "INTERACTION", "STOCK"]   # MAJOR allergy, MAJOR interaction, MODERATE stock
    # acceptance 2: citations match source ids
    assert all(c["source_id"] == x["source_id"] for x in w if x["source_id"] for c in x["citations"][:1])
    assert w[0]["source_id"] == "kb-di-006" and w[0]["citations"] and out["kb_missing"] == []
    assert out["stock_ok"] is False and out["highest_severity"] == "MAJOR"
    # acceptance 4: no write tool, approval request for pharmacist
    ar = r.approval_request
    assert ar.action_kind == "pharmacy_warning_decision" and ar.required_role == "pharmacist"
    assert ar.allowed_decisions == ["approve", "override", "reject"] and ar.draft_ref == "RX-1"
    assert not any(t in ("save_summary_draft", "precheck_claim") for _, t, _ in a.tools.calls)
    assert r.disclaimer.startswith("AI-generated suggestion") and r.reply == "3 warning(s), highest MAJOR. Pharmacist decision required."
    assert all(x["explanation_source"] == "model" for x in w)


def test_template_fallback_and_no_warnings():
    def bad(model_cls, system, user):  # ungrounded reference -> retry -> template
        return WarningTexts(items=[{"warning_id": "W1", "explanation": "x", "source_refs": [{"type": "kb", "id": "kb-zzz"}]}])
    r = go(PharmacySafetyAgent(llm=FakeLLM(bad), tools=tools(), retrieve_fn=rag))
    assert r.status == "COMPLETED" and "explanation_fallback" in r.warnings
    assert all(x["explanation_source"] == "template" for x in r.result["warnings"])
    assert r.result["warnings"][0]["explanation"].startswith("ALLERGY warning (MAJOR) for Amoxicillin")
    # no warnings -> no approval request, no model call
    clean = {"prescription_id": "RX-2", "patient_id": "P-2", "warnings": [], "items": [
        {"drug_id": "D1", "drug_name": "Para", "drug_class": "analgesic", "quantity": 5, "on_hand": 50}]}
    llm = FakeLLM(llm_ok)
    r = go(PharmacySafetyAgent(llm=llm, tools=tools(clean, {"items": []}), retrieve_fn=rag), "RX-2")
    assert r.result["reply"] == "No warnings found." and r.approval_request is None and llm.calls == []


def test_missing_kb_and_required_tool_failure():
    async def nokb(q, k, f, agent=None):
        return RagResult()
    r = go(PharmacySafetyAgent(llm=FakeLLM(llm_ok), tools=tools(), retrieve_fn=nokb))
    assert r.result["kb_missing"] == ["W1", "W2"] and r.result["warnings"][0]["citations"] == []
    nf = StubToolClient({"pharmacy.get_prescription": ToolResult(ok=False, error=ToolError(code="NOT_FOUND", message="x", status=404))})
    r = go(PharmacySafetyAgent(llm=FakeLLM(llm_ok), tools=nf, retrieve_fn=rag), "NOPE")
    assert r.status == "FAILED" and r.error["code"] == "NOT_FOUND"


def test_prompts_v1_v2():
    for v in ("v1", "v2"):
        s = load_step(v, "check_prescription", "warning_text")["system"]
        assert "Never give a diagnosis or treatment advice." in s and "<data>" in s and "Use only the records supplied" in s
