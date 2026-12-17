"""operations-metrics-mcp on :8207 (uvicorn mcp_servers.operations_metrics_mcp.server:app --port 8207)."""
from __future__ import annotations

from common.mcp.server import McpServer, make_mcp_server
from mcp_servers.operations_metrics_mcp.tools import Backends, make_tools

NAME = "operations_metrics"


def make_server(urls: dict | None = None, transport=None, runner=None, **kw) -> McpServer:
    return make_mcp_server(NAME, make_tools(Backends(urls, transport, runner)), **kw)


server = make_server()
app = server.app
