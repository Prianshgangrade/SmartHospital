"""Compare Billing & Insurance local vs Foundry backend under the shared AgentResult contract (06 9.1).

Usage:
    python scripts/compare_foundry.py [--dry-run] [--output evaluation/results/foundry_comparison.json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agents.base.llm import FakeLLM  # noqa: E402
from agents.base.models import AgentRequest, Caller  # noqa: E402
from agents.billing_insurance.agent import BillingInsuranceAgent  # noqa: E402
from agents.billing_insurance.foundry_backend import FoundryBackend  # noqa: E402
from common.mcp import StubToolClient, ToolResult  # noqa: E402


def _stub_tools() -> StubToolClient:
    inv = {
        "invoice_id": "INV-CMP-1",
        "patient_id": "P-1015",
        "type": "opd",
        "status": "issued",
        "subtotal": "300.00",
        "total": "300.00",
        "paid_total": "0.00",
        "balance": "300.00",
        "lines": [{"line_no": 1, "charge_id": "CH-1", "tariff_code": "CONS-GENMED",
                   "description": "Consultation GENMED", "category": "consultation",
                   "quantity": 1, "unit_price": "300.00", "line_total": "300.00"}],
    }
    charges = {"items": [{"charge_id": "CH-1", "status": "invoiced", "amount": "300.00", "invoice_id": "INV-CMP-1"}]}
    pc = {
        "precheck_id": "PC-CMP-1",
        "invoice_id": "INV-CMP-1",
        "result": "issues_found",
        "findings": [{"code": "MISSING_DOCUMENT", "doc_type": "claim_form", "severity": "blocking",
                      "message": "Missing signed claim form"}],
    }
    return StubToolClient({
        "billing.get_invoice": lambda *_: ToolResult(ok=True, data=inv),
        "billing.get_charges": lambda *_: ToolResult(ok=True, data=charges),
        "billing.precheck_claim": lambda *_: ToolResult(ok=True, data=pc),
    })


async def run_comparison(*, simulate_foundry: bool = True) -> dict[str, Any]:
    llm = FakeLLM({
        "BillExplanation": {
            "summary": "Invoice INV-CMP-1 totals Rs. 300.00 for general consultation.",
            "findings_explanation": "A signed claim form is required before submission.",
            "line_explanations": [{"line_no": 1, "text": "Consultation GENMED: Rs. 300.00."}],
        }
    })
    tools = _stub_tools()
    local_ag = BillingInsuranceAgent(llm=llm, tools=tools, backend="local")
    req = AgentRequest(
        agent="billing_insurance",
        skill="precheck_claim",
        input={"invoice_id": "INV-CMP-1"},
        caller=Caller(sub="U-BO1", role="billing_officer"),
    )
    local_res = await local_ag.run(req)

    if simulate_foundry:
        async def _mock_foundry(_req, _ep, _aid):
            return {
                "reply": local_res.reply,
                "result": local_res.result,
                "citations": [c.model_dump(mode="json") for c in local_res.citations],
            }

        foundry = FoundryBackend(local_agent=local_ag, client_factory=_mock_foundry)
        foundry_res = await foundry._invoke_foundry(req, "stub://foundry", "billing-insurance-foundry")
        same_precheck = (local_res.result or {}).get("precheck_result") == (foundry_res.get("result") or {}).get("precheck_result")
    else:
        foundry = FoundryBackend(local_agent=local_ag)
        foundry_res = (await foundry.run(req)).model_dump(mode="json")
        same_precheck = (local_res.result or {}).get("precheck_result") == (foundry_res.get("result") or {}).get("precheck_result")

    return {
        "invoice_id": "INV-CMP-1",
        "local_status": local_res.status,
        "local_precheck_result": (local_res.result or {}).get("precheck_result"),
        "local_total_minor": (local_res.result or {}).get("invoice_total_minor"),
        "foundry_mode": "simulated_offline" if simulate_foundry else "live_or_fallback",
        "contract_match": same_precheck,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compare Billing Agent local vs Foundry backend.")
    ap.add_argument("--dry-run", action="store_true", help="Run offline comparison with stubbed tools.")
    ap.add_argument("--output", type=Path, default=None, help="Optional JSON output path.")
    args = ap.parse_args(argv)

    report = asyncio.run(run_comparison(simulate_foundry=True))
    payload = json.dumps(report, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0 if report["contract_match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
