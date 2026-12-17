# Observability: what is live locally and what is a template for Azure

Source of truth: `context/07-observability.md`. This page says what actually runs today on the native local stack (uvicorn per service, SQLite, local bus) and what exists only as files ready for Azure. Nothing in `monitoring/` has been deployed: the Azure subscription has provider and permission limits, and no `az` command was run.

## Live locally (works now)

| Capability | How | Where to see it |
|---|---|---|
| JSON structured logs, one object per line | `common/logging.py` (`setup_logging`): fields `ts level service event trace_id correlation_id patient_ref user_role operation duration_ms status error_code exception audit ...`; unknown and forbidden keys are dropped (`dropped_fields`), phone/e-mail/bearer patterns are scrubbed | stdout of each uvicorn process (redirect to `.run/logs/<key>.log` or `.work/*.log`) |
| Correlation id on every request and event | `CorrelationMiddleware` reads or creates `X-Correlation-Id` (`c-<12 hex>`), echoes it in the response and every error body, passes it in event envelopes | `grep <id> <logs>` follows one request across services (local equivalent of QRY-003) |
| Error body and error codes | `common/errors.py`, exception handlers; catalogue in `monitoring/error_catalogue.md` | any 4xx/5xx response |
| Health | `GET /health` (liveness) and `GET /ready` (database + bus checks, `ok`/`fail` only) on every component | `curl localhost:<port>/ready` |
| Audit log lines | `audit=true` lines (`audit.read`, `audit.write`, `access.denied`, `auth.*`) plus the `audit_log` table | logs; `GET /v1/audit` (administrator) |
| Metrics in process | `common/metrics.py` records every `sh.*` metric (names and dimensions of 07 section 2); in tests and when no exporter is configured they are held in memory (`get_total`) | unit tests; exported only when the exporter is on |
| Traces and metrics to Azure Monitor | `setup_telemetry` calls `configure_azure_monitor` ONLY when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set (and `ENV_NAME` is not `test`); otherwise it is a no-op | Application Insights, once the variable is set |
| Event health on the local bus | `.work/bus.db` (`LocalBus`): `deliveries` rows with `status` `pending` / `done` / `dead`, `delivery_count`, `dead_reason` | `sqlite3 .work/bus.db "select subscription,status,count(*) from deliveries group by 1,2"`; `bus.pending_count(sub)`, `bus.dead_letters(sub)` |
| Privacy scan of logs | `tools/telemetry_privacy_check.py <path>`: fails (exit 1) if a log contains a synthetic fixture name, phone or canary note (05 section 7) | run after a scenario, test: `pytest tools/test_telemetry_privacy_check.py` |
| Fault drills against the native stack | `monitoring/drills/drill_N_*.sh` (below) | `monitoring/drills/` |

Turning on Azure telemetry locally: put `APPLICATIONINSIGHTS_CONNECTION_STRING` in `.env` (the value comes from Application Insights); nothing else changes. Metrics are exported every 60 s. Until then everything above except the Azure Monitor export works.

## Templates, ready for Azure (not deployed)

| Artifact | Path | Applied by |
|---|---|---|
| 6 workbooks (platform health, API and dependencies, clinical operations, messaging, agents and LLM, security and audit) with parameters `TimeRange`, `Service`, `Bin` | `monitoring/workbooks/*.json` + `monitoring/workbook.arm.json` | `apply_monitoring.sh workbooks` |
| Query pack: 6 reference queries (QRY-001..006), 21 own (QRY-010..030, QRY-040..043), 9 SLO queries (QRY-031..039) | `monitoring/queries/*.kql`, `pack.json` | `apply_monitoring.sh queries` (query pack `sh-query-pack`) |
| 13 alert rules as code (ALR-001..013) | `monitoring/alerts/alr-*.json` | `apply_monitoring.sh alerts` |
| Action group (e-mail + optional Teams webhook) | `monitoring/action_group.json` | `apply_monitoring.sh group` |
| Availability tests `avail-gateway`, `avail-search-slots` | `monitoring/availability.json` | `apply_monitoring.sh avail` |
| 9 SLO definitions | `monitoring/slo.json` | read by workbook 01 |
| Runbook for the 13 alerts, error catalogue | `monitoring/runbook.md`, `monitoring/error_catalogue.md` | humans |
| Diagnostic settings, budget | steps `diag`, `budget` of `apply.py` | `apply_monitoring.sh diag|budget` |

`monitoring/apply_monitoring.sh --dry-run [step]` prints every `az` command with placeholder values and makes no call (works without `.env` and without Azure). A real run loads `.env` and `.env.generated`, substitutes the `__TOKEN__` placeholders (07 section 1.3) and runs `az` create-or-update commands, so it is safe to repeat. Alert and query files are standalone: the KQL can be pasted into the Logs blade once telemetry flows. Column names follow the workspace-based Application Insights schema and should be confirmed once in the Logs blade.

Not applicable or deliberately simplified: no Redis panel (Redis is not used); workbook `Bin` is a dropdown rather than derived from the range; Service Bus platform metrics need the `diag` step and a registered Service Bus provider (BLOCKED on the current subscription, so the local bus is used instead).

## Local drills

All drills print UTC `INJECT_AT` / `RESTORE_AT`; fill `monitoring/drills/drill_report_template.md` and copy it to `docs/drills/DRL-00N.md`. The drill helper is `monitoring/drills/local_drill.py`.

| Drill | Local script | Fault | What to look for locally |
|---|---|---|---|
| DRL-001 | `drill_1_stop_service.sh inject` / `restore` | stop lab-service (port 8106) | pending rows for `lab-service` grow in `.work/bus.db`; callers log `DEP_UNAVAILABLE` / `circuit.open`; after restore the backlog drains |
| DRL-002 | `drill_2_slow_db.sh [seconds]` | exclusive lock on the appointment SQLite file | slow `POST /v1/appointments` (`duration_ms` in logs), then 5xx `DB_ERROR` |
| DRL-003 | `drill_3_wrong_model.sh inject` / `restore` | orchestrator restarted with `CHAT_DEPLOYMENT=wrong-deployment` | chat returns the friendly error; logs `llm.failed`; `sh.llm.errors` |
| DRL-004 | `drill_4_forged_tokens.sh [count]` | 20 forged tokens / other-patient reads | all 401/403; `auth.failed` and `access.denied` lines; run `tools/telemetry_privacy_check.py` on the logs afterwards |
| DRL-005 | `drill_5_malformed_event.sh [topic]` | malformed `LabResultReady` on `lab-events` | `event.dead_lettered`, `EVENT_SCHEMA_INVALID`, a `failed_work` row, `bus.dead_letters(sub)` non-empty |

The Azure forms of the drills (revision deactivation, `pg_sleep` trigger, `az containerapp update`) are in `context/07-observability.md` section 11.2; they need the deployed system.

## Privacy and retention

No names, phones, addresses, insurance ids, free text, lab values, prompts or `patient_id` in logs, traces or metric dimensions; only the keyed `patient_ref`. Metric dimensions come from fixed small sets (07 section 2.2). Operational telemetry retention is 30 days. Prompt and response text is never logged (token counts only).
