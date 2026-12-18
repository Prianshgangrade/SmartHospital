# pharmacy_mcp (MCP server)

MCP server (FastMCP, streamable HTTP at `/mcp`) exposing the `pharmacy` tools to AI agents. It holds no database: every tool calls the owning microservice over HTTP using a service credential and the caller's identity.

| | |
|---|---|
| Port (VM / compose) | `8205` (`/mcp`, `/health`, `/metrics`) |
| Used by agents | pharmacy_safety |

## Tools used by agents
- `check_stock`
- `get_prescription`

Which agent may call which tool is decided by the allow-list in `guardrails/tools.py`, not by this server.

## Files
- `server.py` - server entry point (`uvicorn mcp_servers.pharmacy_mcp.server:app`)
- `tools.py` - tool definitions and backend client calls
- `tests/` - unit tests

## Run and test
```bash
python -m pytest mcp_servers/pharmacy_mcp/tests -q
```
