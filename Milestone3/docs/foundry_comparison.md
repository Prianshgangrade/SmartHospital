# Billing & Insurance Agent — Local vs Azure AI Foundry Comparison

## 1. Architecture Summary

Per architecture decision D40, the Billing & Insurance agent (`agents/billing_insurance/`) supports two backends selectable via `BILLING_BACKEND=local|foundry` under the shared `AgentRequest` -> `AgentResult` contract:

- **Local backend (`agents/billing_insurance/agent.py`):** Calls `billing-mcp` tools directly (`billing.get_invoice`, `billing.get_charges`, `billing.precheck_claim`), runs deterministic anomaly checks and tariff KB citation lookup (`kb-tariff-*`), verifies monetary figures with `guardrails.grounding_billing`, and falls back to `rules.template_explanation` if model formatting fails.
- **Foundry backend (`agents/billing_insurance/foundry_backend.py`):** Provisions `billing-insurance-foundry` via `infra/foundry_setup.py` using `agents/billing_insurance/prompts/foundry_v1.md` and the public `billing-mcp` endpoint (`FOUNDRY_MCP_URL`, JWT + `X-Gateway-Key`), and wraps execution with transparent fallback (`_local_fallback`) whenever `FOUNDRY_PROJECT_ENDPOINT` or `FOUNDRY_AGENT_ID` is unset or an invocation fails.

## 2. Offline Verification (`scripts/compare_foundry.py --dry-run`)

| Check | Observed Result |
|---|---|
| `infra/foundry_setup.py --dry-run` | Exit 0 (`billing-insurance-foundry`, model `gpt-6-luna`, tool `billing_mcp`) |
| `scripts/compare_foundry.py --dry-run` | Exit 0 (`local_status=COMPLETED`, `local_precheck_result=PRECHECKED_ISSUES`, `local_total_minor=30000`, `foundry_mode=simulated_offline`, `contract_match=true`) |
| Automatic fallback unit tests (`agents/billing_insurance/tests/test_billing_insurance.py`) | Verified local fallback on missing env / Foundry error |

## 3. Live Azure Verification Status

**UNVERIFIED LOCALLY:** Live Azure AI Foundry creation and execution require `azure-ai-projects` installed in a cloud/deploy environment, a human-supplied `FOUNDRY_PROJECT_ENDPOINT`, and a deployed `billing-mcp` ingress URL.
