# Orchestrator (LangGraph)

Routes a user's chat message to the right domain agent, runs approvals and keeps conversation state.

| | |
|---|---|
| Port | `8300` (`/v1/chat`, `/v1/approvals/{task_id}/decision`, `/v1/operations/brief`, `/health`, `/metrics`) |
| Database | its own (`DATABASE_URL_ORCHESTRATOR`): checkpoints, approvals, consented preferences |
| Agent calls | `AGENT_MODE=a2a` (HTTP JSON-RPC to each agent) or `inprocess` |

## What it does
- `router.py` / `graph.py` - picks the agent for the message and the user's role; red flags are checked before any LLM call
- `approvals.py`, `scheduler.py` - L2 tasks pause for human approval (executed with the approver's JWT); unapproved tasks expire after `APPROVAL_TIMEOUT_MIN`
- `memory.py` - stores patient preferences only when both consents are given; old checkpoints are purged after `CHECKPOINT_RETENTION_DAYS`
- `service.py`, `api.py` - chat service and REST endpoints

## Run and test
```bash
python -m uvicorn agents.orchestrator.main:app --port 8300
python -m pytest agents/orchestrator/tests -q
```
