# appointment_mcp (MCP server)

MCP server (FastMCP, streamable HTTP at `/mcp`) exposing the `appointment` tools to AI agents. It holds no database: every tool calls the owning microservice over HTTP using a service credential and the caller's identity.

| | |
|---|---|
| Port (VM / compose) | `8201` (`/mcp`, `/health`, `/metrics`) |
| Used by agents | concierge |

## Tools used by agents
- `book_appointment`
- `cancel`
- `list_appointments`
- `reschedule`
- `search_slots`

Which agent may call which tool is decided by the allow-list in `guardrails/tools.py`, not by this server.

## Files
- `server.py` - server entry point (`uvicorn mcp_servers.appointment_mcp.server:app`)
- `tools.py` - tool definitions and backend client calls
- `tests/` - unit tests

## Run and test
```bash
python -m pytest mcp_servers/appointment_mcp/tests -q
```
