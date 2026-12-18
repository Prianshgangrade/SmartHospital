# Clinical Docs Agent

Drafts encounter and discharge summaries from the record. A doctor must approve before anything is saved or released.

| | |
|---|---|
| Port (VM / compose) | `8303` (A2A JSON-RPC 2.0 endpoint, `/metrics`, `/health`) |
| Autonomy level | L2 (see `docs/design_note.md` section 5) |
| Allowed roles | doctor |
| Uses RAG | yes |

## Allowed MCP tools (enforced in `guardrails/tools.py`)
- `emr_read.get_encounter`
- `emr_read.get_orders`
- `emr_read.get_results`
- `emr_read.save_summary_draft`

Any other tool is blocked (`tool_not_allowed`). At most 8 tool calls and 6 LLM calls per run.

## Files
- `agent.py` - the agent pipeline (code selects tools; the LLM extracts or phrases text only)
- `models.py` - Pydantic input/output models
- `prompts/` - versioned prompt files (`v1`, `v2`)
- `a2a_server.py` - A2A server entry point (`uvicorn agents.clinical_docs.a2a_server:app`)
- `tests/` - unit tests with a scripted LLM (no Azure needed)

## Run and test
```bash
python -m pytest agents/clinical_docs/tests -q
python -m evaluation.run_eval --set clinical_docs --mode stubbed
```
Live model evaluation: `--mode live` (needs `AOAI_*` in `.env`). Results: `docs/evaluation_report.md`.
