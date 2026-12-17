"""A2A server for clinical-docs-agent (:8303)."""
from agents.base.a2a import make_a2a_app
from agents.clinical_docs.agent import ClinicalDocsAgent
from common.mcp import HttpToolClient

agent = ClinicalDocsAgent(tools=HttpToolClient())
app = make_a2a_app(agent)
