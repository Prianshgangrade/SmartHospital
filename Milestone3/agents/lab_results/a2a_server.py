"""A2A server for lab-results-agent (:8304)."""
from agents.base.a2a import make_a2a_app
from agents.lab_results.agent import LabResultsAgent
from common.mcp import HttpToolClient

agent = LabResultsAgent(tools=HttpToolClient())
app = make_a2a_app(agent)
