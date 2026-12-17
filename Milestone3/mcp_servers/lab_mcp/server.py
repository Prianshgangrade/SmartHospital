"""lab-mcp on :8204. Run: python -m uvicorn mcp_servers.lab_mcp.server:app --port 8204 (MCP endpoint /mcp)."""
from common.mcp import make_mcp_server
from mcp_servers.lab_mcp.tools import SPECS

server = make_mcp_server("lab", SPECS)
app = server.app
