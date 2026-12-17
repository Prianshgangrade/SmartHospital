# Smart Hospital Platform (Milestone 3)

Capstone training project: a CityCare (fictional) hospital platform with 10 FastAPI microservices,
7 MCP servers, 7 domain AI agents, a LangGraph orchestrator, a web frontend (`frontend/`, `:8080`),
PostgreSQL + Alembic migrations, Azure OpenAI + Azure Blob Storage integration, and Prometheus/Grafana
+ Azure Monitor observability.

Requirements: [milestone3-spec.txt](docs/spec/milestone3-spec.txt) (`Smart Hospital Milestone3.pdf`).
Architecture & design ground truth: [01-architecture.md](context/01-architecture.md) and its sibling files in `context/`.

> **Disclaimer.** All data is synthetic (Faker, fixed seed). This is a training exercise, not a
> medical device. Agents give decision support only, every agent output is labelled AI-generated,
> and nothing here may be used for real clinical, triage, prescribing or billing decisions.

## Deployment Modes

1. **Docker Compose on Azure VM (Automated via CI/CD on `main`):**
   - Workflows: `../.github/workflows/milestone3-ci.yml` and `../.github/workflows/milestone3-deploy.yml`
     (plus `Milestone3/.github/workflows/ci.yml` and `deploy.yml`).
   - Stack: [docker-compose.vm.yml](docker-compose.vm.yml) + [scripts/deploy_vm.sh](scripts/deploy_vm.sh)
   - Services brought up on VM:
     - PostgreSQL (`postgres:16.6-alpine` + [infra/postgres/init-dbs.sh](infra/postgres/init-dbs.sh) creating 11 isolated databases)
     - Auto-migration + synthetic seeding + local KB ingest (`migrate` -> [scripts/migrate.sh](scripts/migrate.sh))
     - 10 microservices (`:8101`–`:8110`), 7 MCP servers (`:8201`–`:8207`), 7 A2A agents (`:8301`–`:8307`), Orchestrator (`:8300`)
     - Web Frontend Portal & API proxy (`:8080`)
     - Prometheus (`:9090` + alert rules + `postgres-exporter` + `cadvisor`) and Grafana (`:3000` with 7 provisioned dashboards)
2. **Azure PaaS / Container Apps (`infra/` Azure CLI path):**
   - Copy `.env.example` to `.env`, review [infra/provision.sh](infra/provision.sh) (`--dry-run` first), and configure Azure Container Apps / Key Vault / ACR / Service Bus / APIM as needed.
   - Clean up tagged Azure resources later with [infra/teardown.sh](infra/teardown.sh).

## Local Offline Verification & Quick Start

```powershell
# Lint checks
.\.venv\Scripts\ruff.exe check --select F,E9,W,I,UP017,UP035,UP037 .

# Offline test suite (unit, contract, acceptance, security, evaluation, docs, containers, CI/CD)
.\.venv\Scripts\python.exe -m pytest -m "not azure and not e2e" -q

# Monitoring pack validation
.\.venv\Scripts\python.exe -m pytest monitoring/tests/ -q

# OpenAPI schema sync check
.\.venv\Scripts\python.exe scripts/export_openapi.py --check

# Telemetry PII privacy check
.\.venv\Scripts\python.exe tools/telemetry_privacy_check.py docs
```

## Repo Map

```
README.md              .env.example           pyproject.toml          docker-compose*.yml
frontend/              Web SPA UI & reverse API proxy (:8080)
context/               Ground-truth architecture, contracts, events, models, rules, agents, observability
docs/                  Spec, design note, test report, evaluation report, demo script, drills (DRL-001..006)
infra/                 Azure CLI provision/teardown, postgres/init-dbs.sh, APIM templates, foundry_setup.py
scripts/               deploy_vm.sh, migrate.sh, seed_all.py, setup_servicebus.py, export_openapi.py, ...
common/                Shared config, logging, metrics (/metrics), db, HTTP client/circuit breaker, MCP, events
events/                Event catalogue, 19 v1 schemas + examples, topology.json
services/              10 isolated FastAPI microservices (each with app/, tests/, migrations/, Dockerfile, openapi.json, README.md)
mcp_servers/           7 FastAPI MCP servers (:8201..:8207)
agents/                LangGraph orchestrator (:8300) + 7 domain A2A agents (:8301..:8307)
guardrails/            Red-flag rules, diagnosis filter, PII masking, prompt-injection & tool allowlists
rag/                   Chunking, ingestion, retrieval with chat-only fallback
evaluation/            470 golden & safety test cases + runner + reports
monitoring/            Prometheus config/alerts, 7 Grafana dashboards, Azure Workbooks, KQL pack, SLOs, alerts, runbook
tests/                 Acceptance, security, container, CI/CD, doc/boundary, E2E, and Locust load tests
tools/                 DLQ replay, shcli CLI, telemetry_privacy_check.py
```

## Environment & Known Constraints

- **Offline / Unverified Locally:** No Docker engine is installed locally; live Docker Compose startup, live VM deployment, live Azure OpenAI / Blob Storage / Service Bus calls, and live GitHub Actions execution are verified only after CI build and VM deployment ([test_report.md](docs/test_report.md)).
- **Shared Subscription Limits:** As noted in [observability.md](docs/observability.md), `Microsoft.ServiceBus` and `Microsoft.ApiManagement` were unregistered on the reference Azure subscription; VM deployments default to `LocalBus` (`BUS_BACKEND=local`) unless `SERVICEBUS_CONNECTION_STRING` / `BUS_BACKEND=servicebus` is supplied.
- **Chat-Only Azure OpenAI Support:** When `LLM_MODE=real` with `AOAI_ENDPOINT`, `AOAI_API_KEY`, and `CHAT_DEPLOYMENT` set (even without an embeddings deployment), `rag/retrieve.py` and `agents/base/llm.py` fall back cleanly to local 256-dim KB vectors.
