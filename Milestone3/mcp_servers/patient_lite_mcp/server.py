"""patient-lite-mcp on :8202. Run: python -m uvicorn mcp_servers.patient_lite_mcp.server:app --port 8202."""
from common.mcp import make_mcp_server
from mcp_servers.patient_lite_mcp.tools import SPECS

server = make_mcp_server("patient_lite", SPECS)
app = server.app
