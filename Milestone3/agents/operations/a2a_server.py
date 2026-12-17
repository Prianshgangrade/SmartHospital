"""A2A server for operations-agent (:8307)."""
from agents.base.a2a import make_a2a_app
from agents.operations.agent import OperationsAgent
from common.mcp import HttpToolClient

agent = OperationsAgent(tools=HttpToolClient())
app = make_a2a_app(agent)
