"""A2A server for pharmacy-safety-agent (:8305)."""
from agents.base.a2a import make_a2a_app
from agents.pharmacy_safety.agent import PharmacySafetyAgent
from common.mcp import HttpToolClient

agent = PharmacySafetyAgent(tools=HttpToolClient())
app = make_a2a_app(agent)
