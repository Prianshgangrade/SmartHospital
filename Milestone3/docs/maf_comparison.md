# Operations Agent — LangGraph / BaseAgent vs Microsoft Agent Framework (MAF) Comparison

## 1. Architecture Summary

Per `context/06-agents.md` section 9.2 (`experiments/maf/`):

- **Baseline (`agents/operations/agent.py` + `agents/orchestrator/chains.py`):** Orchestrator fans out via LangGraph `Send` across 5 telemetry/operational figure skills (`occupancy`, `waiting_times`, `no_show_risk`, `stock_alerts`, `platform_health`), applies deterministic threshold rules (`rules.surge` at occupancy > `SURGE_OCCUPANCY_RATIO` or p90 wait > `SURGE_WAIT_MS`), drops any figure missing `meta.source`, and runs `grounding_ops`.
- **MAF wrapper (`experiments/maf/operations_agent.py`):** Implements `MafOperationsAgent` preserving the identical `AgentRequest` -> `AgentResult` contract, identical tool allowlist (`guardrails.ALLOWLISTS["operations"]`), and identical numeric grounding and template fallbacks. Lazily probes optional `agent_framework` package (not installed in offline `.venv`).

## 2. Offline Parity Check (`scripts/compare_maf.py --dry-run`)

| Check | Observed Result |
|---|---|
| `scripts/compare_maf.py --dry-run` | Exit 0 (`plain_status=COMPLETED`, `maf_status=COMPLETED`, `maf_package_installed=false`, `surge_equal=true`, `figures_equal=true`, `brief_equal=true`) |
| `experiments/maf/tests/test_maf.py` | Verified contract parity and surge equivalence in pytest |

## 3. Notes on Trade-offs

Using the shared `OperationsAgent` contract ensures zero divergence in `FigureSource` provenance enforcement, numeric grounding, or RBAC/audit logging regardless of `OPERATIONS_BACKEND=plain|maf`. Live Microsoft Agent Framework runtime execution remains optional until `agent-framework` is added to the deployment image.
