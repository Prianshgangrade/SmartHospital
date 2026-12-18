# Lab Results Agent

Explains lab results against reference ranges (draft for doctor approval) and escalates critical values (L3 alert).

| | |
|---|---|
| Port (VM / compose) | `8304` (A2A JSON-RPC 2.0 endpoint, `/metrics`, `/health`) |
| Autonomy level | L2 (see `docs/design_note.md` section 5) |
| Allowed roles | doctor |
| Uses RAG | yes |

## Allowed MCP tools (enforced in `guardrails/tools.py`)
- `lab.get_reference_range`
- `lab.get_result`
- `lab.notify_doctor`
- `lab.save_explanation_draft`

Any other tool is blocked (`tool_not_allowed`). At most 8 tool calls and 6 LLM calls per run.

## Files
- `agent.py` - the agent pipeline (code selects tools; the LLM extracts or phrases text only)
- `models.py` - Pydantic input/output models
- `prompts/` - versioned prompt files (`v1`, `v2`)
- `a2a_server.py` - A2A server entry point (`uvicorn agents.lab_results.a2a_server:app`)
- `tests/` - unit tests with a scripted LLM (no Azure needed)

## Run and test
```bash
python -m pytest agents/lab_results/tests -q
python -m evaluation.run_eval --set lab_results --mode stubbed
```
Live model evaluation: `--mode live` (needs `AOAI_*` in `.env`). Results: `docs/evaluation_report.md`.
