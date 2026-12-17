# Smart Hospital Platform (Milestone 3)

Capstone training project: a CityCare (fictional) hospital platform with 10 FastAPI services,
7 MCP servers, 7 AI agents and an orchestrator, running on Azure (Container Apps, PostgreSQL,
Service Bus, Azure OpenAI, AI Search, Key Vault, Blob, API Management, Application Insights).
Requirements: `docs/spec/milestone3-spec.txt`. Design ground truth: `context/01-architecture.md`
and its sibling files (ports, routes, events, data models, domain rules, agents, observability).

> **Disclaimer.** All data is synthetic (Faker, fixed seed). This is a training exercise, not a
> medical device. Agents give decision support only, every agent output is labelled AI-generated,
> and nothing here may be used for real clinical, triage, prescribing or billing decisions.

## Prerequisites

- Windows with Git Bash, Python 3.12, Azure CLI (`az`), `jq` optional.
- An Azure login with Owner on resource group `Demo` (northcentralus). No Docker engine is needed.
- An existing Azure OpenAI / Foundry resource with deployments `gpt-6-luna` and
  `text-embedding-3-small`, and an existing storage account (both are reused, not recreated).

## Human steps, in order

1. `az login`, then `az account set --subscription <id>`.
2. `cp .env.example .env` and fill the values. Fill every line marked `# SECRET` yourself
   (portal paths are in the comments). Never paste secrets into chat or commit `.env`.
3. Ask a subscription admin to run `az provider register -n Microsoft.ServiceBus` and
   `az provider register -n Microsoft.ApiManagement` (you cannot; events and the gateway wait for it).
4. `python harness/verify_azure.py --list` shows the read-only Azure checks; run the ones you need.
5. `bash infra/provision.sh --dry-run`, read the plan, then run it for real once approved.
   It is create-or-reuse and tags everything `project=smarthospital`.
6. Later: `bash infra/teardown.sh` removes only resources tagged `project=smarthospital`
   (never the resource group, never untagged resources).

## How the harness works

- `harness/features.json` is the single list of features (id, description, `test_cmd`, status).
  A feature is done only when its one test command passes and the quality gate is green.
- `harness/progress.md` is the session log: current stage, decisions, pinned versions, blockers.
- `harness/hooks/` plus `.claude/settings.json` protect secrets (`.env` is never read by agents),
  block destructive Azure commands and enforce the boundaries of `CLAUDE.md`.
- `bash harness/quality_gate.sh` runs ruff, unit tests (`pytest -m "not azure and not e2e"`),
  boundary checks and docs checks. It never touches Azure.
- Test modes: unit (default, in-memory backends), `-m azure` (live resources), `-m e2e` (gateway).

## Starting a Claude Code session

Open this folder, then have the session read `CLAUDE.md` and `harness/progress.md` first, pick the
next pending feature in `harness/features.json`, implement it, run its `test_cmd`, run the quality
gate, and update `progress.md`. Context files under `context/` win over any guess.

## Repo map

```
CLAUDE.md  README.md  .env.example  pyproject.toml  requirements*.txt
context/       ground-truth design (01 ... 07)       docs/   spec, design note, test report, drills
harness/       features, progress, quality gate, verify scripts, hooks
infra/         provision.sh teardown.sh foundry_setup.py apim/
scripts/       run_local.sh migrate.sh deploy.sh fetch_secrets.sh ...
common/ events/ guardrails/ rag/ evaluation/ data/ monitoring/ tools/ (shcli)
services/      10 FastAPI services      mcp_servers/   7 MCP servers
agents/        orchestrator + 7 agents  tests/ experiments/  .github/workflows/
```

## Known limitations

- Shared resource group `Demo`: we cannot create resource groups or register providers, so
  everything is created inside `Demo` with the `shm3` prefix plus a random suffix and the tags.
- `Microsoft.ServiceBus` and `Microsoft.ApiManagement` are not registered; those features stay
  blocked until an admin registers them (provisioning checks and prints the exact command).
- No local Docker: images are built with `az acr build`; `docker-compose.yml` is unverified
  locally (it may be checked later on the Ubuntu VM `PrianshVM` in `Demo`).
- Spec test T10 ("clean resource group") is a documented deviation: it becomes a second
  deployment inside `Demo` with a different `AZ_SUFFIX`.
- Optional stretch items (Managed Grafana needs `Microsoft.Dashboard`, Foundry track, MAF) may stay unverified.
