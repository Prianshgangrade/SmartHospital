"""appointment-mcp on :8201. Run: python -m uvicorn mcp_servers.appointment_mcp.server:app --port 8201."""
from common.mcp import make_mcp_server
from mcp_servers.appointment_mcp.tools import SPECS

server = make_mcp_server("appointment", SPECS)
app = server.app
