"""A2A server for billing-insurance-agent (:8306)."""
from agents.base.a2a import make_a2a_app
from agents.billing_insurance.agent import BillingInsuranceAgent
from common.mcp import HttpToolClient

agent = BillingInsuranceAgent(tools=HttpToolClient())
app = make_a2a_app(agent)
