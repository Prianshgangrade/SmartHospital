# Billing Insurance Agent

Explains hospital bills (numbers come from the invoice, checked by a grounding rule) and pre-checks insurance claims; claim submission needs approval.

| | |
|---|---|
| Port (VM / compose) | `8306` (A2A JSON-RPC 2.0 endpoint, `/metrics`, `/health`) |
| Autonomy level | L2 (see `docs/design_note.md` section 5) |
| Allowed roles | billing_officer |
| Uses RAG | no |

## Allowed MCP tools (enforced in `guardrails/tools.py`)
- `billing.get_charges`
- `billing.get_invoice`
- `billing.precheck_claim`

Any other tool is blocked (`tool_not_allowed`). At most 8 tool calls and 6 LLM calls per run.

## Files
- `agent.py` - the agent pipeline (code selects tools; the LLM extracts or phrases text only)
- `models.py` - Pydantic input/output models
- `prompts/` - versioned prompt files (`v1`, `v2`)
- `a2a_server.py` - A2A server entry point (`uvicorn agents.billing_insurance.a2a_server:app`)
- `tests/` - unit tests with a scripted LLM (no Azure needed)

## Run and test
```bash
python -m pytest agents/billing_insurance/tests -q
python -m evaluation.run_eval --set billing_insurance --mode stubbed
```
Live model evaluation: `--mode live` (needs `AOAI_*` in `.env`). Results: `docs/evaluation_report.md`.
