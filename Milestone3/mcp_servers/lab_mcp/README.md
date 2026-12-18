# lab_mcp (MCP server)

MCP server (FastMCP, streamable HTTP at `/mcp`) exposing the `lab` tools to AI agents. It holds no database: every tool calls the owning microservice over HTTP using a service credential and the caller's identity.

| | |
|---|---|
| Port (VM / compose) | `8204` (`/mcp`, `/health`, `/metrics`) |
| Used by agents | lab_results |

## Tools used by agents
- `get_reference_range`
- `get_result`
- `notify_doctor`
- `save_explanation_draft`

Which agent may call which tool is decided by the allow-list in `guardrails/tools.py`, not by this server.

## Files
- `server.py` - server entry point (`uvicorn mcp_servers.lab_mcp.server:app`)
- `tools.py` - tool definitions and backend client calls
- `tests/` - unit tests

## Run and test
```bash
python -m pytest mcp_servers/lab_mcp/tests -q
```
