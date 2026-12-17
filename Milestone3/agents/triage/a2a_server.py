"""A2A server for triage-agent (:8302)."""
from agents.base.a2a import make_a2a_app
from agents.triage.agent import TriageAgent
from common.mcp import HttpToolClient

agent = TriageAgent(tools=HttpToolClient())
app = make_a2a_app(agent)
