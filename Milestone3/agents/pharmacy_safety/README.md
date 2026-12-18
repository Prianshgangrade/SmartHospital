# Pharmacy Safety Agent

Checks a prescription for allergy conflicts and stock; major warnings need a pharmacist decision.

| | |
|---|---|
| Port (VM / compose) | `8305` (A2A JSON-RPC 2.0 endpoint, `/metrics`, `/health`) |
| Autonomy level | L1 (see `docs/design_note.md` section 5) |
| Allowed roles | doctor, pharmacist |
| Uses RAG | no |

## Allowed MCP tools (enforced in `guardrails/tools.py`)
- `emr_read.get_allergies`
- `pharmacy.check_stock`
- `pharmacy.get_prescription`

Any other tool is blocked (`tool_not_allowed`). At most 8 tool calls and 6 LLM calls per run.

## Files
- `agent.py` - the agent pipeline (code selects tools; the LLM extracts or phrases text only)
- `models.py` - Pydantic input/output models
- `prompts/` - versioned prompt files (`v1`, `v2`)
- `a2a_server.py` - A2A server entry point (`uvicorn agents.pharmacy_safety.a2a_server:app`)
- `tests/` - unit tests with a scripted LLM (no Azure needed)

## Run and test
```bash
python -m pytest agents/pharmacy_safety/tests -q
python -m evaluation.run_eval --set pharmacy_safety --mode stubbed
```
Live model evaluation: `--mode live` (needs `AOAI_*` in `.env`). Results: `docs/evaluation_report.md`.
