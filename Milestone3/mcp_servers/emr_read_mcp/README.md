# emr_read_mcp (MCP server)

MCP server (FastMCP, streamable HTTP at `/mcp`) exposing the `emr_read` tools to AI agents. It holds no database: every tool calls the owning microservice over HTTP using a service credential and the caller's identity.

| | |
|---|---|
| Port (VM / compose) | `8203` (`/mcp`, `/health`, `/metrics`) |
| Used by agents | clinical_docs, pharmacy_safety, triage |

## Tools used by agents
- `create_triage_note`
- `get_allergies`
- `get_encounter`
- `get_orders`
- `get_results`
- `get_vitals`
- `save_summary_draft`

Which agent may call which tool is decided by the allow-list in `guardrails/tools.py`, not by this server.

## Files
- `server.py` - server entry point (`uvicorn mcp_servers.emr_read_mcp.server:app`)
- `tools.py` - tool definitions and backend client calls
- `tests/` - unit tests

## Run and test
```bash
python -m pytest mcp_servers/emr_read_mcp/tests -q
```
