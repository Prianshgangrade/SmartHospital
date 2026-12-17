"""A2A server for concierge-agent (:8301)."""
from agents.base.a2a import make_a2a_app
from agents.concierge.agent import ConciergeAgent
from common.mcp import HttpToolClient

agent = ConciergeAgent(tools=HttpToolClient())
app = make_a2a_app(agent)
