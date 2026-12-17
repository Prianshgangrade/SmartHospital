# Verification & Test Report

## 1. Environment & Scope Constraints

- **Offline / local harness execution:** Unit, contract, event, agent, orchestrator, evaluation, security, frontend, container-static, CI/CD-static, monitoring-pack, and architecture-boundary checks execute offline against in-memory/temp SQLite, `InMemoryBus`, `FakeLLM`/`FakeEmbeddings`, `StubToolClient`, and mocked SDK clients (`PostgresJsonSaver` checkpointer round-trip, `AzureOpenAI` client config modes, `ServiceBusBus` adapter).
- **Explicitly UNVERIFIED items:**
  - Live Azure deployments, APIM gateway end-to-end checks (`@pytest.mark.e2e`), and live Azure integration tests (`@pytest.mark.azure`, Service Bus / Key Vault / PostgreSQL Flexible Server / Azure OpenAI / AI Search / Foundry / Log Analytics) remain deselected/unverified locally.
  - `docker-compose.yml` and `docker-compose.vm.yml` (including `postgres`, `migrate` with `AUTO_SEED=true`, `frontend`, `prometheus`, and `grafana`) are statically validated for YAML syntax and service coverage, but marked **UNVERIFIED** at runtime locally because no Docker engine run was executed locally.
  - Live VM deployment (`scripts/deploy_vm.sh`), Prometheus/Grafana scraping against live containers, live PostgreSQL 16 execution, and GitHub Actions runner execution are unverified locally.

## 2. Offline Verification Summary

| Check | Command | Observed Result |
|---|---|---|
| Full offline pytest suite | `.\.venv\Scripts\python.exe -m pytest -m "not azure and not e2e" -q` | **282 passed, 3 deselected** (`@pytest.mark.azure` / `@pytest.mark.e2e`) |
| Monitoring pack tests | `.\.venv\Scripts\python.exe -m pytest monitoring/tests/ -q` | **3 passed** |
| Evaluation dataset validation | `.\.venv\Scripts\python.exe -m evaluation.tools.validate_sets` | **reviewed 470/470** (exit 0) |
| Stubbed AI evaluation suite | `.\.venv\Scripts\python.exe -m evaluation.run_eval --set all --mode stubbed` | **100.00% across all 12 groups** (exit 0; baseline report `eval-08958fc7.json`) |
| Telemetry & docs privacy scan | `.\.venv\Scripts\python.exe tools/telemetry_privacy_check.py docs` | **0 hit(s)** (exit 0) |
| OpenAPI export consistency | `.\.venv\Scripts\python.exe scripts/export_openapi.py --check` | **11 OpenAPI specifications up to date** (exit 0) |
| Service Bus topology dry-run | `.\.venv\Scripts\python.exe scripts/setup_servicebus.py --dry-run` | Exit 0 (topics & subscriptions validated) |
| Offline Foundry / MAF parity | `scripts/compare_foundry.py --dry-run` / `scripts/compare_maf.py --dry-run` | Exit 0 (`contract_match=true`, `brief_equal=true`) |
| Ruff lint & CI checks | `.\.venv\Scripts\ruff.exe check --select F,E9,W,I,UP017,UP035,UP037 .` | **All checks passed** |

## 3. Infrastructure & Observability Additions

- **PostgreSQL & Alembic Migrations:** Added `infra/postgres/init-dbs.sh` (POSIX `/bin/sh`, 11 isolated databases + roles), `common/alembic_env.py`, per-service `alembic.ini` + `migrations/` for all 10 microservices and `agents/orchestrator`, `PostgresJsonSaver` in `agents/orchestrator/memory.py`, `postgres-exporter`, and automatic seeding + KB ingest via `AUTO_SEED=true` in `scripts/migrate.sh` (locally smoke-tested with SQLite Alembic `upgrade head`).
- **Azure OpenAI, RAG & Blob Storage:** Updated `agents/base/llm.py` (`_aoai_kwargs`, `_client`, `_sync_client`, `ResilientEmbedder`) for chat-only or full Azure OpenAI setups, aligned `rag/retrieve.py` + `rag/store.py` for automatic empty-store and dimension matching, updated `services/billing/app/pdf.py` with Azure Blob Storage persistence (`STORAGE_CONNECTION_STRING` / `STORAGE_ACCOUNT_URL`), upgraded `ServiceBusBus` in `common/events/bus.py` (`dead_letters`, `pending_count`, `ping`, `close`), and added `scripts/setup_servicebus.py`.
- **Web Frontend & Full Prometheus/Grafana Observability:** Added `frontend/` SPA & reverse proxy (`:8080`), `/metrics` Prometheus exposition (HTTP latency histogram buckets, DB latency histogram, dependency calls, circuit breakers, RAG queries, outbox backlog gauges) across services/MCP/A2A/frontend, `monitoring/prometheus/prometheus.yml` + `alerts.yml` (`:9090`), `postgres-exporter` + `cadvisor`, and all 6 domain Grafana dashboards + overview dashboard (`monitoring/grafana/`, `:3000`).
