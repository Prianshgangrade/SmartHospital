# Verification & Test Report

## 1. Environment & Scope Constraints

- **Offline / local harness execution:** Unit, contract, event, agent, orchestrator, evaluation, security, container-static, CI/CD-static, monitoring-pack, and architecture-boundary checks execute offline against in-memory/temp SQLite, `InMemoryBus`, `FakeLLM`/`FakeEmbeddings`, and `StubToolClient`.
- **Explicitly UNVERIFIED items:**
  - Live Azure deployments, APIM gateway end-to-end checks (`@pytest.mark.e2e`), and live Azure integration tests (`@pytest.mark.azure`, Service Bus / Key Vault / PostgreSQL Flexible Server / Azure OpenAI / AI Search / Foundry / Log Analytics) remain deselected/unverified locally (`Microsoft.ServiceBus` and `Microsoft.ApiManagement` resource providers are unregistered on the target subscription and no Azure deployment has been executed).
  - `docker-compose.yml` is statically validated for YAML syntax and service coverage but marked **UNVERIFIED** at runtime because no Docker engine is installed locally.
  - Live GitHub Actions runner execution and Azure OIDC login are unverified locally.

## 2. Offline Verification Summary

| Check | Command | Observed Result |
|---|---|---|
| Full offline pytest suite | `.\.venv\Scripts\python.exe -m pytest -m "not azure and not e2e" -q` | **274 passed, 3 deselected** (`@pytest.mark.azure` / `@pytest.mark.e2e`) |
| Monitoring pack tests | `.\.venv\Scripts\python.exe -m pytest monitoring/tests/ -q` | **3 passed** |
| Evaluation dataset validation | `.\.venv\Scripts\python.exe -m evaluation.tools.validate_sets` | **reviewed 470/470** (exit 0) |
| Stubbed AI evaluation suite | `.\.venv\Scripts\python.exe -m evaluation.run_eval --set all --mode stubbed --report` | **100.00% across all 12 groups** (exit 0; `eval-08958fc7.json`) |
| Telemetry & docs privacy scan | `.\.venv\Scripts\python.exe tools/telemetry_privacy_check.py docs` | **scanned 16 file(s), 0 hit(s)** (exit 0) |
| OpenAPI export consistency | `.\.venv\Scripts\python.exe scripts/export_openapi.py --check` | **11 OpenAPI specifications up to date** (exit 0) |
| Offline Foundry / MAF parity | `scripts/compare_foundry.py --dry-run` / `scripts/compare_maf.py --dry-run` | Exit 0 (`contract_match=true`, `brief_equal=true`) |
