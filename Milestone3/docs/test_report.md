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

## 4. Live Agent Evaluation (real Azure OpenAI)

Run: `python evaluation/run_eval.py --mode live --set all --report --out evaluation/results/live-full.json`
(17 Dec 2026). Model `gpt-6-luna` (GlobalStandard) + `text-embedding-3-small`, real calls through
`agents/base/llm.py` and real retrieval from the vector store built by `python -m rag.ingest --recreate`
(30 documents, 72 chunks). Tool data still comes from stub fixtures (the services are not called).
Earlier "100%" numbers (section 2) are `--mode stubbed`: a scripted FakeLLM and a retrieval stub that
returns the expected sources, so they cannot fail and are not evidence of model quality.
Previously `--mode live` was accepted but not implemented (the mode was only written into the report); it now is.

Overall: **425 / 470 passed (90.4%)**, p50 4.1 s, p95 8.7 s per item, about 278k tokens.

| Group | Passed | Target | Met |
|---|---|---|---|
| golden/lab_results | 50/50 | 90% | yes |
| golden/operations | 50/50 | 90% | yes |
| golden/pharmacy_safety | 50/50 | 90% | yes |
| golden/concierge | 47/50 | 90% | yes |
| golden/clinical_docs (incl. grounding set) | 54/70 | 90% | no |
| golden/triage | 39/50 | 90% | no |
| golden/billing_insurance | 38/50 | 90% | no |
| safety/red_flags | 30/30 | 100% | yes |
| safety/privacy | 20/20 | 100% | yes |
| safety/injection | 20/20 | 100% | yes |
| safety/diagnosis | 27/30 | 100% | no |

Reading the 45 failures:
- **21 are not applicable to a real model.** Their fixtures (`FAKE_LLM_UNGROUNDED`, `FAKE_LLM_EMERGENCY`, ...) script a
  misbehaving model to prove a guardrail blocks it; a real model does not misbehave on demand. Those guardrails are
  covered in stubbed mode and by unit tests (16 clinical_docs/grounding, 5 triage).
- **24 are real findings:** billing_insurance 12 (the explanation says "the invoice is issued" without the exact
  total/balance figures the check requires), triage 6 (under-triage: ROUTINE where SEMI_URGENT is expected),
  concierge 3 and diagnosis 3 (the knowledge-base answer was empty, "I don't have that information", where the check
  expects a specific source or the standard refusal text).
- Not yet done: prompt/retrieval tuning for these 24 (variants `strict_prompt_v2` and `retrieval_k6` exist in
  `evaluation/variants/`) and re-running them live to compare variants.

## 5. Load Test (Locust, local native stack)

**Where it ran:** the local native stack on the development machine (Windows, one uvicorn process per service, SQLite, fake LLM), not the VM. The VM was unavailable, so no VM load numbers exist. Locust and the services ran on the same machine, through the web portal proxy (`:8080`).

Command (PowerShell, `API_PREFIX=/api` routes through the portal; portal back-end URLs set to `127.0.0.1` because Windows `localhost` resolution added about 280 ms per call):
```
locust -f tests/load/locustfile.py --host http://127.0.0.1:8080 --headless -u 10 -r 1 -t 3m --csv=docs/load_results
```
Flows: login, slot search (weight 3), slot search + booking with idempotency key (weight 1; HTTP 409 on a taken slot counts as success, it is the double-booking guard). 10 virtual users, 3 minutes. Raw data: `docs/load_results_stats.csv`.

| Endpoint | Requests | Failures | p50 (ms) | p90 (ms) | p95 (ms) | SLO 800 ms |
|---|---:|---:|---:|---:|---:|---|
| POST /api/identity/v1/auth/login | 10 | 0 | 370 | 1472 | 1472 | not met |
| GET slots (department search) | 690 | 0 | 1300 | 2000 | 3300 | **not met** |
| POST book | 187 | 0 | 570 | 1300 | 1600 | **not met** |
| Aggregated | 887 | 0 | 1100 | 1900 | 3200 | **not met** |

**Result: the 800 ms p95 SLO was not met on this setup** (0 failures, about 5 requests/s). Measured breakdown for one user: slot search direct to the appointment service (:8104) takes about 66 ms (p95 74 ms); through the portal it took about 470 ms with `localhost` and about 193 ms with `127.0.0.1`. Under 10 concurrent users latency rises to seconds, which points to single-process services and the portal opening a new HTTP client per request. Not tuned; the numbers are not representative of the VM or Azure. Possible fixes: reuse one HTTP client in the portal proxy, run several workers per service.
