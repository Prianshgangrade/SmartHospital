"""billing-mcp :8206.  uvicorn mcp_servers.billing_mcp.server:app --port 8206"""
from common.mcp import make_mcp_server
from mcp_servers.billing_mcp.tools import TOOLS

server = make_mcp_server("billing", TOOLS)
app = server.app
