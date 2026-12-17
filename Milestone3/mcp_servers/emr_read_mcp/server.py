"""emr-read-mcp on :8203. Run: python -m uvicorn mcp_servers.emr_read_mcp.server:app --port 8203."""
from common.mcp import make_mcp_server
from mcp_servers.emr_read_mcp.tools import SPECS

server = make_mcp_server("emr_read", SPECS)
app = server.app
