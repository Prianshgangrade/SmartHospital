"""pharmacy-mcp :8205.  uvicorn mcp_servers.pharmacy_mcp.server:app --port 8205"""
from common.mcp import make_mcp_server
from mcp_servers.pharmacy_mcp.tools import TOOLS

server = make_mcp_server("pharmacy", TOOLS)
app = server.app
