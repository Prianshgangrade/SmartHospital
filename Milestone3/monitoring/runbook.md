# Runbook - Smart Hospital Platform

How to use: each alert in `monitoring/alerts/` links to its section here (`#alr-nnn-<name>`). Every section has the same four labels: **Meaning**, **Confirm**, **Mitigate**, **Escalate**, plus **Related**.

Where to look first
- Dashboards: six workbooks in `monitoring/workbooks/` (01 platform health, 02 API and dependencies, 03 clinical operations, 04 messaging, 05 agents and LLM, 06 security and audit).
- Follow one request across services with the correlation id: run `monitoring/queries/QRY-003-follow-correlation.kql` (replace `c-8841` by the id; it is in the `X-Correlation-Id` response header and in every error body). Locally, `grep <id> .run/logs/*.log` does the same on the JSON logs.
- Error codes and what to do per code: `monitoring/error_catalogue.md`.
- Locally (native stack) there is no Azure Monitor: the same signals are the JSON log lines, `GET /health`, `GET /ready` and the local bus tables (see `docs/observability.md`).

## ALR-001 service-down
**Meaning:** a component or the gateway is unreachable (availability test failed from 2 locations, or a min-replica-1 app has fewer than 1 replica).
**Confirm:** availability results per location (QRY-031); replicas chart (D1-P01); if only `avail-search-slots` fails, the probe token has probably expired: re-run `monitoring/apply_monitoring.sh avail` first. Check for a recent deployment (QRY-020).
**Mitigate:** roll back to the previous revision (`scripts/rollback.sh <key>`), restart the revision, scale up. Locally: restart the process (`python -m uvicorn services.<svc>.app.main:app --port <port>`).
**Escalate:** service owner.
**Related:** D1-P01, D1-P04, QRY-020, QRY-031; codes `DEP_UNAVAILABLE`, `DEP_TIMEOUT`.

## ALR-002 high-failure-rate
**Meaning:** more than 5 percent of requests of one service failed with 5xx (at least 20 requests in 5 minutes).
**Confirm:** failures view and application map: which service, which `error_code` (QRY-021), recent deployment (QRY-020)?
**Mitigate:** roll back, restart, scale up; check the failing dependency (QRY-023).
**Escalate:** service owner.
**Related:** D1-P03, D2-P02, QRY-001, QRY-021, QRY-023; codes `INTERNAL_ERROR`, `DEP_TIMEOUT`, `DEP_UNAVAILABLE`.

## ALR-003 booking-latency
**Meaning:** p95 of `POST /v1/appointments` is above 800 ms (at least 10 calls in 10 minutes).
**Confirm:** QRY-010 for `POST /v1/appointments`; slow `db.query` spans (QRY-022); PostgreSQL CPU and connections (D2-P03).
**Mitigate:** remove the cause (long query, lock, trigger), scale the app, restore database capacity; compare dashboards before and after.
**Escalate:** service owner.
**Related:** D2-P01, D2-P03, QRY-010, QRY-022, SLO-002.

## ALR-004 dead-letter-messages
**Meaning:** events were dead-lettered (Service Bus dead letters present for 15 minutes, or more than 5 dead-lettered in 10 minutes).
**Confirm:** which subscription (QRY-006); the failed-work list (`GET /v1/admin/failed-work`, QRY-014); the log event `event.dead_lettered` and its `error_code`. One bad message or a broken consumer?
**Mitigate:** fix the consumer or the data; `POST /v1/admin/failed-work/{id}/redrive` valid items; discard malformed items with a reason; `tools/dlq_replay.py` lists or purges the dead-letter queue.
**Escalate:** platform owner.
**Related:** D4-P01, D4-P07, QRY-006, QRY-014; codes `EVENT_DEAD_LETTER`, `EVENT_SCHEMA_INVALID`; SLO-006.

## ALR-005 event-backlog
**Meaning:** the oldest message on a critical subscription is older than 2 minutes (`emr-events/lab-service`, `emr-events/pharmacy-service`, `lab-events/emr-service`, `lab-events/notification-service`).
**Confirm:** QRY-019 plus consumer replicas and scale rule; slow database?
**Mitigate:** scale consumers, fix the slow query, pause producers temporarily if needed. Locally: restart the stopped consumer; the backlog drains on its own.
**Escalate:** platform owner.
**Related:** D4-P02, D4-P05, QRY-013, QRY-019; code `EVENT_PUBLISH_FAILED`.

## ALR-006 critical-lab-alert-late
**Meaning:** a critical lab value was not acknowledged within `CRITICAL_ACK_TARGET_MIN`.
**Confirm:** trace the alert from lab-service to notification and agent: QRY-003 with the alert's correlation id; look for `critical_alert.*` and `notification.*` events.
**Mitigate:** re-send manually (`POST /v1/notifications` with key `critical-<alert_id>`), call the doctor, fix the failing hop.
**Escalate:** clinical lead and service owner.
**Related:** D3-P05, QRY-015, SLO-005, SLO-009.

## ALR-007 container-instability
**Meaning:** an app restarted more than 3 times in 15 minutes.
**Confirm:** `ContainerAppSystemLogs_CL` for the app (reason, exit code); `config.invalid` logs (CONFIG_ERROR); out-of-memory (memory chart D1-P02).
**Mitigate:** fix the configuration or secret, roll back, raise the memory limit.
**Escalate:** service owner.
**Related:** D1-P01, D1-P02; code `CONFIG_ERROR`.

## ALR-008 database-pressure
**Meaning:** PostgreSQL CPU above 85 percent or connections above 80 percent of `max_connections`.
**Confirm:** D2-P03; slow queries; connection count per service; is a load test running?
**Mitigate:** reduce parallelism, kill the offending session, raise the PostgreSQL SKU, lower app max replicas.
**Escalate:** platform owner.
**Related:** D2-P03, QRY-022; code `DB_ERROR`.

## ALR-009 llm-throttling
**Meaning:** Azure OpenAI throttling: 429 rate above 10 percent of model calls.
**Confirm:** `sh.llm.errors` by deployment (QRY-028); quota in Azure OpenAI.
**Mitigate:** reduce parallelism, raise capacity (`CHAT_CAPACITY`), fall back to the rule-based flow for booking (the concierge degrades to a friendly error; the REST booking path stays).
**Escalate:** platform owner.
**Related:** D5-P06, QRY-028; codes `LLM_RATE_LIMIT`, `LLM_TIMEOUT`.

## ALR-010 guardrail-spike
**Meaning:** guardrail blocks in the last hour are above 3 times the 7-day hourly baseline (and at least 5).
**Confirm:** `sh.agent.guardrail_blocks` by rule (D5-P03); recent prompt, model or deployment change?
**Mitigate:** roll back the prompt or revision; if the pattern looks like an attack, handle as ALR-011.
**Escalate:** AI lead.
**Related:** D5-P03, QRY-004; code `GUARDRAIL_BLOCKED`.

## ALR-011 suspicious-access
**Meaning:** a burst of forbidden access, forged or expired tokens, or after-hours access to restricted records by a non-clinical role.
**Confirm:** who, which role, which records, when: QRY-005, QRY-030, QRY-040, QRY-041; audit rows via `GET /v1/audit`. Locally: `grep access.denied .run/logs/*.log`.
**Mitigate:** disable the account or token (identity user disable), rotate `gateway-shared-key` if leaked, block the source IP, review the audit log.
**Escalate:** security contact.
**Related:** D6-P01..D6-P05; codes `AUTH_INVALID`, `AUTH_FORBIDDEN`.

## ALR-012 token-budget
**Meaning:** daily token or estimated cost budget exceeded.
**Confirm:** QRY-016 per agent; an unusual loop or a load test?
**Mitigate:** lower `MAX_TOKENS_PER_REQUEST` or `DAILY_TOKEN_BUDGET`, stop the runaway job; the orchestrator already blocks with rule `token_budget`.
**Escalate:** AI lead.
**Related:** D5-P05, QRY-016.

## ALR-013 monthly-budget
**Meaning:** the Azure monthly budget reached 80 or 100 percent.
**Confirm:** cost analysis by resource.
**Mitigate:** `scripts/scale_all.sh 0`, `infra/teardown.sh --pause`, delete test data.
**Escalate:** platform owner.
**Related:** cost controls in `docs/observability.md`.
