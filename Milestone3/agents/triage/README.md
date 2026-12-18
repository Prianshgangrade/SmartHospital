# Triage Agent

Advisory symptom triage. Deterministic red-flag rules run before any LLM call; produces a triage level and a triage note.

| | |
|---|---|
| Port (VM / compose) | `8302` (A2A JSON-RPC 2.0 endpoint, `/metrics`, `/health`) |
| Autonomy level | L1 (see `docs/design_note.md` section 5) |
| Allowed roles | doctor, nurse |
| Uses RAG | yes |

## Allowed MCP tools (enforced in `guardrails/tools.py`)
- `emr_read.create_triage_note`
- `emr_read.get_allergies`
- `emr_read.get_vitals`

Any other tool is blocked (`tool_not_allowed`). At most 8 tool calls and 6 LLM calls per run.

## Files
- `agent.py` - the agent pipeline (code selects tools; the LLM extracts or phrases text only)
- `models.py` - Pydantic input/output models
- `prompts/` - versioned prompt files (`v1`, `v2`)
- `a2a_server.py` - A2A server entry point (`uvicorn agents.triage.a2a_server:app`)
- `tests/` - unit tests with a scripted LLM (no Azure needed)

## Run and test
```bash
python -m pytest agents/triage/tests -q
python -m evaluation.run_eval --set triage --mode stubbed
```
Live model evaluation: `--mode live` (needs `AOAI_*` in `.env`). Results: `docs/evaluation_report.md`.
