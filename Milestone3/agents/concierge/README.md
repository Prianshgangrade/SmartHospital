# Concierge Agent

Books, reschedules and cancels appointments by chat (writes only after explicit user confirmation) and answers hospital FAQs from the knowledge base (RAG).

| | |
|---|---|
| Port (VM / compose) | `8301` (A2A JSON-RPC 2.0 endpoint, `/metrics`, `/health`) |
| Autonomy level | L3 (see `docs/design_note.md` section 5) |
| Allowed roles | patient, receptionist |
| Uses RAG | yes |

## Allowed MCP tools (enforced in `guardrails/tools.py`)
- `appointment.book_appointment`
- `appointment.cancel`
- `appointment.list_appointments`
- `appointment.reschedule`
- `appointment.search_slots`
- `patient_lite.get_patient_contact`

Any other tool is blocked (`tool_not_allowed`). At most 8 tool calls and 6 LLM calls per run.

## Files
- `agent.py` - the agent pipeline (code selects tools; the LLM extracts or phrases text only)
- `models.py` - Pydantic input/output models
- `prompts/` - versioned prompt files (`v1`, `v2`)
- `a2a_server.py` - A2A server entry point (`uvicorn agents.concierge.a2a_server:app`)
- `tests/` - unit tests with a scripted LLM (no Azure needed)

## Run and test
```bash
python -m pytest agents/concierge/tests -q
python -m evaluation.run_eval --set concierge --mode stubbed
```
Live model evaluation: `--mode live` (needs `AOAI_*` in `.env`). Results: `docs/evaluation_report.md`.
