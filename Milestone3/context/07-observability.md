# 07 - Observability

Ground truth for telemetry, logging, tracing, errors, health, dashboards, queries, alerts, SLOs, runbook, drills and the `common` instrumentation API of the Smart Hospital Platform. Spec sources: 7.1-7.12 (names and values copied verbatim where the spec fixes them), 4.3, 4.4, 5.4, 6.3, 10.2 (T5, T8, T9), 12.2, 13. Authority: 01 > 05 > 02 > 03 > 04 > 06 > 07; names of components, ports, topics, events, env vars come from 01 and are used unchanged. Where this file defines a name 01 lacks, it is listed in section 14 ("Names defined here") and section 15 ("Additions needed in other files"). Never put real endpoints, regions, resource names or secrets in monitoring files: use the `__TOKEN__` substitution of section 1.3.

## 1. Principles, layers, monitoring pack

### 1.1 Principles (spec 7.1, condensed to rules)

| # | Rule | Enforced by |
|---|---|---|
| P1 | Three signals, one story: metrics say something is wrong, traces say where, logs say why; all three carry `correlation_id` and `trace_id`. | `common.middleware`, `common.logging`, section 3 |
| P2 | Instrument from the first commit: every component calls `setup_telemetry`, `setup_logging`, `install_middleware`, exposes `/health` + `/ready` (section 6). | template (D50), quality gate |
| P3 | Technical AND clinical-operations views: latency/errors plus waiting time, lab turnaround, occupancy, no-show rate. | dashboards 2, 3 |
| P4 | Events and AI are first-class: queue depth, dead letters, tokens, guardrail blocks, approval delay. | dashboards 4, 5 |
| P5 | Alert on user impact; every alert has a runbook entry. | section 9, 11 |
| P6 | Protect patients: pseudonymous `patient_ref`, no names/phones/addresses/insurance ids/free text/lab values/prompts in any telemetry. | section 4.5, 12.1 |

### 1.2 Layers and sources (spec 7.2)

| Layer | Watch | Source in this project |
|---|---|---|
| Platform | replicas, restarts, CPU, memory, scale events, ingress status codes, image pull errors | Container Apps platform metrics + `ContainerAppSystemLogs_CL` |
| API and services | request rate, errors, duration (RED) per service and operation; dependency calls; exceptions | App Insights (`AppRequests`, `AppDependencies`, `AppExceptions`) from OTel auto-instrumentation |
| Data stores | PostgreSQL CPU, connections, query duration, storage | PostgreSQL platform metrics (`AzureMetrics` via diagnostic setting) + `db.query` spans. Redis is not used (D6): no hit-rate panel. |
| Messaging | active/dead-letter messages, oldest age, publish/consume rate, end-to-end latency, outbox backlog | Service Bus platform metrics (`AzureMetrics`) + custom `sh.events.*` + `sh.outbox.*` |
| Agents and LLM | runs, success, duration, tool calls, guardrail blocks, approvals, tokens, model latency, 429s | custom `sh.agent.*`, `sh.llm.*`, spans `agent.run`, `llm.call`, `tool.call` |
| Clinical operations | bookings, no-shows, OPD wait, lab turnaround, critical alerts, prescriptions, stock alerts, occupancy | custom `sh.*` business metrics |
| Security and audit | failed logins, 403, unusual access, token errors, abuse | `sh.auth.failures`, log events `access.denied`, `audit.*`, gateway 401/429 |

### 1.3 Files of the monitoring pack

All paths relative to repo root. Everything is created-or-updated by name, so re-running is safe (spec 1.7 criterion 1).

| Path | Content |
|---|---|
| `monitoring/workbooks/01-platform-health.json` ... `06-security-audit.json` | six Azure Workbook templates (gallery JSON, `Notebook/1.0`); one per dashboard of section 7 |
| `monitoring/workbook.arm.json` | one ARM wrapper (`Microsoft.Insights/workbooks`) deployed once per workbook with parameters `workbookName`, `displayName`, `serializedData`, `sourceId` (Application Insights id), `workspaceId` |
| `monitoring/queries/QRY-NNN-<slug>.kql` + `monitoring/queries/pack.json` | the query pack (section 8); `pack.json` = array of `{id, file, title, purpose, tables, tags}` |
| `monitoring/alerts/alr-NNN-<slug>.json` | one file per alert id (section 9.1) |
| `monitoring/action_group.json` | action group definition (section 9.2) |
| `monitoring/availability.json` | the two availability tests (section 9.3) |
| `monitoring/slo.json` | the 9 SLO definitions (section 10) |
| `monitoring/runbook.md` | runbook (section 11); heading per alert `## ALR-NNN <slug>` so the anchor is `#alr-nnn-<slug>` |
| `monitoring/error_catalogue.md` | generated from the table in section 5.2 by `python monitoring/apply.py catalogue` |
| `monitoring/drills/drill_report_template.md`, `monitoring/drills/post_incident_review_template.md` | templates (section 11.3, 11.4); filled copies go to `docs/drills/` (01) |
| `monitoring/apply.py` | helper that reads the JSON files, substitutes tokens, and shells out to `az` (idempotent) |
| `scripts/apply_monitoring.sh` | entry point (D27): `apply_monitoring.sh [diag\|group\|alerts\|avail\|workbooks\|queries\|budget\|all]` (default `all`); loads `.env` then `.env.generated`; runs `python monitoring/apply.py <step>`; prints names only |

Tool decision: `az` CLI (+ `az rest` for the query pack and workbook ARM), no Bicep/Terraform. Steps and commands:

| Step | Command used by `apply.py` |
|---|---|
| `diag` | `az monitor diagnostic-settings create` (create-or-update by name `sh-to-law`) on the Service Bus namespace (`AllMetrics`), PostgreSQL server (`AllMetrics`, `PostgreSQLLogs`), Container Apps environment (`AllMetrics`), Key Vault (`AuditEvent`) -> workspace `AZ_LAW_NAME` |
| `group` | `az monitor action-group create` (idempotent, same name) |
| `alerts` | `az monitor metrics alert create` for `kind=metric`; `az monitor scheduled-query create` for `kind=scheduled_query` (extension `scheduled-query` installed on demand); both are PUT = create-or-update |
| `avail` | `az monitor app-insights web-test create` (kind `standard`, `--locations Id=<loc>` x2) |
| `workbooks` | `az deployment group create -f monitoring/workbook.arm.json` per workbook (name = deterministic uuid5 of the file name) |
| `queries` | `az rest --method put` on `Microsoft.OperationalInsights/queryPacks/<pack>/queries/<id>` (pack name `sh-query-pack`) |
| `budget` | `az consumption budget create` (80 and 100 percent) |

Token substitution (`apply.py` replaces these in every JSON/KQL file before use; the tokens never appear in a deployed artifact): `__SUBSCRIPTION__`, `__RG__`, `__LOCATION__`, `__LAW_ID__`, `__APPI_ID__`, `__APIM_ROLE__` (= `AZ_APIM_NAME`, the `AppRoleName` of gateway telemetry), `__SB_NAMESPACE__` (= `AZ_SERVICEBUS_NAME`), `__PG_NAME__`, `__ACTION_GROUP_ID__`, `__GATEWAY_URL__`, `__APP_PREFIX__` (= `AZ_APP_PREFIX`), `__DAILY_TOKEN_BUDGET__`, `__DAILY_COST_BUDGET__`, `__PG_CONN_THRESHOLD__` (80 percent of the server's `max_connections`, read with `az postgres flexible-server parameter show`), `__PRICE_PROMPT_PER_1K__`, `__PRICE_COMPLETION_PER_1K__`, `__PRICE_EMBED_PER_1K__`, `__WORKING_HOURS_START__`, `__WORKING_HOURS_END__`, `__HOSPITAL_TZ__`, `__CRITICAL_ACK_TARGET_MIN__`.

## 2. Metrics catalogue (spec 7.3)

### 2.1 Rules

- One module owns all instruments: `common/metrics.py` (section 13.3). Services never create their own meters or metric names. A call with a dimension key outside the catalogue, or a value outside its fixed set, raises `ValueError` when `ENV_NAME=test` and is mapped to the value `other` (with a one-time WARNING log `metric.dimension_rejected`) in other modes.
- Instrument kind: Counter -> OTel `Counter` (monotonic, value in `AppMetrics.Sum`); Histogram -> OTel `Histogram` (`Sum`, `ItemCount`, `Min`, `Max`; no percentiles in `AppMetrics`, so percentile panels use the span or log source named in sections 7-8); Gauge -> OTel `ObservableGauge` with a callback (value = `Sum / ItemCount`). Meter name `smarthospital`. Export interval 60 s (default of the Azure Monitor exporter).
- Cardinality: dimension value sets are fixed and small (table 2.2). Never `patient_id`, `patient_ref`, names, appointment/encounter/order ids, free text. Per-entity detail goes to logs and span attributes. Maximum 3 dimensions per metric. Total series budget: under 500 per metric.
- Cloud role name = `SERVICE_NAME` (so the emitting component is the `AppRoleName` column; the `service` dimension is used only where the metric needs the producer/consumer service as a dimension).
- Metrics are emitted AFTER the business transaction commits (never for a rolled-back request, never on an idempotent replay).

### 2.2 Fixed value sets

| Set | Values |
|---|---|
| `channel` | `agent`, `portal`, `reception` (metric values; the stored appointment channel `patient` is reported as `portal`) |
| `department` | the department code (`department_id`, e.g. `DEP-02`) of the 8 seeded departments of D32 (05 2.2: "department = department code") |
| `test_group` | `hematology`, `biochemistry`, `lipids`, `thyroid`, `coagulation`, `other`, `mixed` (05) |
| `status` (critical_alerts) | `sent`, `acknowledged`, `late` |
| `category` (stock) | `analgesic`, `antibiotic`, `cardiovascular`, `antidiabetic`, `gastrointestinal`, `respiratory`, `other` (05) |
| `ward` | the ward code = the ward's `ward_type`: `general`, `icu`, `paediatric`, `maternity`, `emergency` (5 wards, one per type, D32; 02 `Ward.ward_type`) |
| `type` (invoice) | `opd`, `ipd` |
| `event_type` | the 19 events of 01 section 5.3: PatientRegistered, AppointmentBooked, AppointmentRescheduled, AppointmentCancelled, AppointmentNoShow, PatientCheckedIn, LabOrdered, PrescriptionIssued, EncounterClosed, LabResultReady, CriticalLabValueDetected, CriticalLabValueOverdue, MedicationDispensed, StockBelowReorderLevel, PatientAdmitted, PatientDischarged, AdmissionCancelled, InvoiceGenerated, PaymentReceived |
| `service` | the 25 component names of 01 section 1 (kebab-case `SERVICE_NAME`, e.g. `appointment-service`, `billing-mcp` is `billing-mcp`); `apim` for gateway-originated values |
| `topic` | the 7 topics of 01 5.3; `subscription` = the 26 subscription names of 01 5.3 |
| `agent` | `concierge`, `triage`, `clinical_docs`, `lab_results`, `pharmacy_safety`, `billing_insurance`, `operations`, plus `orchestrator` (runs blocked before an agent is chosen) and `system` (token use outside a run: KB ingest, evaluation) |
| `status` (agent.runs) | `ok`, `failed`, `blocked` |
| `rule` (guardrail) | `red_flag`, `diagnosis_language`, `pii_leak`, `injection`, `tool_not_allowed`, `role_denied`, `confirmation_missing`, `ungrounded`, `token_budget` |
| `outcome` (approvals) | `approved`, `rejected`, `expired` |
| `deployment` | the values of `CHAT_DEPLOYMENT` and `EMBED_DEPLOYMENT` (2 values) |
| `kind` (tokens) | `prompt`, `completion`, `embedding` |
| `code` (llm.errors) | `429`, `timeout`, `filter`, `other` |
| `reason` (auth.failures) | `invalid_token`, `expired_token`, `forbidden_role`, `forbidden_scope` (patient-scope or service-scope mismatch), `bad_credentials`, `missing_gateway_key` (exactly the six of 05 1.4 item 4) |
| `kind` (failed_work) | `event`, `notification`, `approval`, `job` |

### 2.3 Catalogue

Names, types and dimensions of rows M01-M21 are spec 7.3 verbatim (the spec row `sh.events.published / consumed` is two instruments, so the spec's 20 rows are 21 names). Rows X01-X07 are additions.

| Id | Metric | Kind | Unit | Dimensions | Emitted by | Trigger point |
|---|---|---|---|---|---|---|
| M01 | `sh.appointments.booked` | Counter | `1` | `channel`, `department` | appointment-service | after commit of a successful `POST /v1/appointments` (201; not on replay). `channel` = the appointment's derived channel (02): `agent` when `X-Via-Agent` is present, `reception` for staff callers, `patient` reported as `portal` |
| M02 | `sh.appointments.noshow` | Counter | `1` | `department` | appointment-service | no-show job commits NO_SHOW (D17) |
| M03 | `sh.opd.wait_ms` | Histogram | `ms` | `department` | appointment-service | appointment moves `checked_in` -> `in_consultation` (02 state machine): value = `consult_started_at` - `check_in_at` |
| M04 | `sh.lab.turnaround_ms` | Histogram | `ms` | `test_group` | lab-service | result entry commit: value = commit time - `LabOrdered.occurred_at`, ONE point per order (05: `test_group` = the common group of the ordered tests or `mixed`) |
| M05 | `sh.lab.critical_alerts` | Counter | `1` | `status` | lab-service | `sent` at critical detection commit (D20); `acknowledged` at `POST .../ack` commit; `late` once per alert by the lab scheduler loop (D20) |
| M06 | `sh.prescriptions.issued` | Counter | `1` | none | emr-service | after commit of a prescription (one per prescription, not per item) |
| M07 | `sh.pharmacy.stock_low` | Counter | `1` | `category` | pharmacy-service | when a dispense moves stock from >= reorder level to below it (same transaction as `StockBelowReorderLevel`) |
| M08 | `sh.beds.occupancy_ratio` | Gauge | `1` | `ward` | bed-ward-service | observable callback: occupied beds / total beds per ward, read from the DB (cached 15 s) |
| M09 | `sh.invoices.generated` | Counter | `1` | `type` | billing-service | after commit of an invoice |
| M10 | `sh.events.published` | Counter | `1` | `event_type`, `service` | every producer (patient, appointment, emr, lab, pharmacy, bed-ward, billing) | outbox relay after Service Bus accepted the message (`service` = producer) |
| M11 | `sh.events.consumed` | Counter | `1` | `event_type`, `service` | every consumer (consumer base, `common.consumer`) | after the handler committed (not for duplicates; `service` = consumer; orchestrator for agent subscriptions) |
| M12 | `sh.events.dead_lettered` | Counter | `1` | `event_type`, `service` | consumer base | right before `dead_letter_message` (after the `failed_work` row, D19); `event_type` = `other` for a malformed envelope |
| M13 | `sh.events.latency_ms` | Histogram | `ms` | `event_type` | consumer base | after a successful handle: now - envelope `occurred_at` |
| M14 | `sh.agent.runs` | Counter | `1` | `agent`, `status` | `agents/base` BaseAgent.run (end of run); orchestrator for `blocked` at the input guard | `ok` normal, `failed` system error, `blocked` guardrail stopped the run |
| M15 | `sh.agent.duration_ms` | Histogram | `ms` | `agent` | BaseAgent.run | end of every run |
| M16 | `sh.agent.guardrail_blocks` | Counter | `1` | `agent`, `rule` | `guardrails` (every blocking decision) | at the block |
| M17 | `sh.agent.approvals` | Counter | `1` | `agent`, `outcome` | orchestrator | on decision (`approved`/`rejected`) and on expiry (`expired`) |
| M18 | `sh.agent.approval_wait_ms` | Histogram | `ms` | `agent` | orchestrator | same moment as M17: decided_at (or expiry time) - created_at |
| M19 | `sh.llm.tokens` | Counter | `1` (tokens) | `deployment`, `kind`, `agent` | `common/llm.py` wrapper | after each model call using the usage block of the response (prompt, completion; embedding on embed calls) |
| M20 | `sh.llm.errors` | Counter | `1` | `code` | `common/llm.py` wrapper | on EACH failed attempt (so a retried 429 counts once per 429) |
| M21 | `sh.auth.failures` | Counter | `1` | `reason`, `service` | `common.auth` dependencies, identity login/token endpoints, gateway-key middleware | at the 401/403 decision, together with the audit row and log event of 4.3 |
| X01 | `sh.outbox.pending` | Gauge | `1` | `service` | every producer | callback: count of outbox rows with `sent_at IS NULL` (dashboard 4 "outbox backlog") |
| X02 | `sh.outbox.oldest_age_s` | Gauge | `s` | `service` | every producer | callback: age of the oldest unsent outbox row (0 when empty) |
| X03 | `sh.events.duplicates` | Counter | `1` | `event_type`, `service` | consumer base | a `processed_events` hit (duplicate acknowledged and ignored) |
| X04 | `sh.events.oldest_age_s` | Gauge | `s` | `topic`, `subscription` | every consumer | callback every 30 s: `peek_messages(1)` on the consumer's own subscription, age = now - `enqueued_time_utc` (0 when empty). Needed because Service Bus has no oldest-age platform metric; drives alert ALR-005 |
| X05 | `sh.failed_work.open` | Gauge | `1` | `service`, `kind` | every component with `failed_work` | callback: rows with status `failed` |
| X06 | `sh.agent.approvals_pending` | Gauge | `1` | `agent` | orchestrator | callback: `approval_tasks` with status `pending` |
| X07 | `sh.lab.critical_ack_ms` | Histogram | `ms` | none | lab-service | at acknowledgement commit: acknowledged_at - detected_at |

Dimension keys are the spec names. Platform metrics used as-is (no custom code): Container Apps `Replicas`, `RestartCount`, `UsageNanoCores`, `WorkingSetBytes`, `Requests`; Service Bus `ActiveMessages`, `DeadletteredMessages`, `IncomingMessages`, `OutgoingMessages` (dimension `EntityName`); PostgreSQL `cpu_percent`, `memory_percent`, `active_connections`, `storage_percent`.

## 3. Tracing and correlation (spec 7.5)

### 3.1 Span catalogue

Tracer name `smarthospital`. Span names are EXACT. "auto" = created by OTel instrumentation (FastAPI, httpx, SQLAlchemy/psycopg, azure-servicebus), configured in `setup_telemetry`; custom spans are created with `common.telemetry.start_span`. No span attribute ever contains prompt text, response text, names, contacts, free text, lab values, or `patient_id` (only `patient_ref`).

| Span | Created by | Kind | Attributes (exact keys) | Value rules |
|---|---|---|---|---|
| `gateway.request` | APIM | server | `route`, `status`, `role`, `correlation_id` | APIM request telemetry in `AppRequests` (`AppRoleName` = `__APIM_ROLE__`) plus one `trace` policy row in `AppTraces` with `Message='gateway.request'` and those four as custom dimensions (policy in D29, outbound section). `route` = API operation URL template; `role` = JWT `role` claim or `anonymous` |
| `http.server` (auto) | each component | server | `route`, `status`, `duration`; plus (added by middleware) `correlation_id`, `user_role`, `patient_ref` (when applicable) | `route` = FastAPI route template (`/v1/appointments/{appointment_id}`), never the concrete URL; `status` = HTTP status int. Request Name in `AppRequests` = `<METHOD> <route template>` (e.g. `POST /v1/appointments`) |
| `db.query` (auto) | each service | client | `db.system`, `db.operation` (statement type: SELECT/INSERT/UPDATE/DELETE), duration | `db.statement` is REPLACED by the privacy processor with the first keyword only; bind values never recorded |
| `event.publish` | outbox relay | producer | `event_type`, `event_id`, `topic`, `attempt` | one span per publish attempt; parent = stored `traceparent` of the outbox row (3.2); status ERROR + `EVENT_PUBLISH_FAILED` on failure |
| `event.consume` | consumer base | consumer | `event_type`, `event_id`, `delivery_count`, `subscription` | parent = the envelope `traceparent`; wraps the handler transaction; status ERROR on abandon/dead-letter with `error.code` |
| `agent.run` | orchestrator (graph run) and every agent (`BaseAgent.run`) | internal | `agent`, `intent`, `status`, `run_id`, `mode` | `agent` per 2.2 set; `intent` = skill/intent key (`book`, `triage`, `discharge_summary`, ...), never user text; `status` ok/failed/blocked; `mode` inprocess/a2a |
| `guardrail.check` | orchestrator (and `guardrails` library inside agents) | internal | `rule`, `result`, `stage` | `rule` per 2.2; `result` `pass`/`block`; `stage` `input`/`output`/`tool` |
| `rag.retrieve` | agents (rag library) | client | `index`, `k`, `hits`, `latency_ms` | `index` = `SEARCH_INDEX` value; `hits` int (0 = empty result); query text NOT recorded |
| `llm.call` | `common/llm.py` wrapper | client | `deployment`, `tokens_in`, `tokens_out`, `kind`, `attempt`, `agent` | `kind` chat/embedding; `tokens_*` ints set at end; one span per attempt; status ERROR with `llm.error_code` (`429`/`timeout`/`filter`/`other`) |
| `tool.call` | agents (client side, `ToolClient`) and MCP servers (server side) | client / server | `tool`, `status`, `duration_ms`, `side`, `mcp_server`, `agent` | `status` ok/error/denied; `side` client/server; arguments are NOT recorded |
| `approval.wait` | orchestrator | internal | `agent`, `role`, `outcome`, `wait_ms` | created AFTER the fact at decision/expiry with explicit `start_time` = task `created_at` and `end_time` = decided/expiry time, parent = `traceparent` stored in `approval_tasks`; `outcome` per 2.2 |

Rules: (1) custom spans use `start_span(...)` as a context manager so exceptions are recorded; (2) the `status` attribute on an `http.server` span is auto; do not duplicate it; (3) attribute keys are lower snake case; (4) sampling: `OTEL_TRACES_SAMPLER_ARG` ratio (default 1.0), parent-based; `event.*` and error spans follow their parent decision.

### 3.2 Propagation

| Hop | Mechanism |
|---|---|
| client -> APIM -> backend | W3C `traceparent` request header (APIM App Insights logger with W3C correlation forwards it); `X-Correlation-Id` set by APIM (D29) |
| service -> service REST | httpx auto-instrumentation injects `traceparent`; `common.http.ServiceClient` also forwards `X-Correlation-Id`, `X-Gateway-Key`, bearer (D15, D34) |
| agent -> MCP | `ToolClient` injects `traceparent` + `X-Correlation-Id` + `X-Agent-Name` explicitly with `inject_headers()` on every streamable-HTTP request (D16); the MCP server extracts them in `common.middleware` before the tool span |
| orchestrator -> agent (A2A) | same headers on the A2A HTTP call; in `inprocess` mode the context is simply the current context (no hop) |
| event envelope | field `traceparent` (spec 4.3) = `current_traceparent()` captured when the outbox row is written (the request/consume span); stored in the outbox row with `correlation_id`; relay sets it back on the envelope unchanged |
| Service Bus message | the envelope JSON is the body; application properties `event_type`, plus the SDK's own `Diagnostic-Id`. The consumer does NOT use `Diagnostic-Id`; it uses the envelope `traceparent` |
| consumer continues the trace | consumer base calls `continue_trace(envelope["traceparent"])` and starts `event.consume` as a child of the producing request span (so `event.publish` and `event.consume` are siblings under the request span; end-to-end view works even when the message waited); events published from inside a handler capture the `event.consume` context and copy `correlation_id` from the consumed envelope |
| scheduler loops | each tick starts a new root trace; a row-driven action (reminder, no-show, critical late) continues the stored `traceparent` of the row when present, else a new root, and always sets `correlation_id` from the row |
| approval resume | `approval_tasks` stores `traceparent` + `correlation_id` at creation; the decision call continues that trace (span link to the HTTP decision request) |

### 3.3 Correlation id

| Rule | Value |
|---|---|
| header | `X-Correlation-Id` (case-insensitive), response header echoes it on every response including errors |
| format | `c-` + 12 lowercase hex (e.g. `c-8f2c1a09b7d4`); the saga override is `c-adm-<admission_id>` (D43) |
| generation | APIM sets it when absent (`c-<RequestId>`, D29); `CorrelationMiddleware` generates one when absent (direct local calls, consumers, schedulers). A supplied value is accepted if it matches `^[A-Za-z0-9_-]{1,64}$`, else replaced and the original is dropped (not logged) |
| context | `common.logging.correlation_id_var` (a `ContextVar[str]`); set by the middleware per request, by the consumer base per message (from the envelope), by schedulers per tick |
| binding | `get_logger()` adds `correlation_id`, `trace_id`, `user_role`, `patient_ref` automatically from context vars; the span attribute `correlation_id` is set on the active server/consumer span; outbox rows, `failed_work`, `approval_tasks`, `audit_log` store it |
| saga override | `bed-ward-service` sets the context correlation id to `c-adm-<admission_id>` when it creates an admission and on discharge/transfer/cancel of that admission; downstream events/chains inherit it from the envelope; `orchestrator` uses it for both discharge-chain stages |
| propagation out | every outbound HTTP/MCP/A2A call and every outbox row carries the current value |

## 4. Structured logs (spec 7.4)

### 4.1 Schema

One JSON object per line on stdout (Container Apps console logs -> Log Analytics) AND the same record through the OpenTelemetry logging handler to App Insights `AppTraces` (`Message` = the event name, `Properties.<field>` = the other fields, `SeverityLevel` = level, `OperationId` = trace id). `LOG_LEVEL` default `INFO` (no DEBUG in Azure).

| Field | Required | Rule |
|---|---|---|
| `ts` | always | UTC ISO-8601 with `Z`, millisecond precision |
| `level` | always | `DEBUG` `INFO` `WARNING` `ERROR` `CRITICAL` |
| `service` | always | `SERVICE_NAME` (component name) |
| `event` | always | dotted lower-case event name from 4.2 (`appointment.booked`) |
| `trace_id` | always | 32 hex of the active trace, or 32 zeros when none |
| `correlation_id` | always | 3.3; `c-none` is never allowed (middleware always sets one) |
| `patient_ref` | when applicable | `common.privacy.patient_ref()` (D39) only; never patient_id/name/phone |
| `user_role` | when applicable | role of the caller (`patient`, `doctor`, `service`, ...), never the user's name or `sub` |
| `operation` | when applicable | `<METHOD> <route template>` for requests, or the job/handler name |
| `duration_ms` | when applicable | integer |
| `status` | when applicable | HTTP status int, or outcome word for non-HTTP events |
| `error_code` | on errors | code from section 5.2 |
| `exception` | on errors | `<ExceptionClass>: <scrubbed message>` + trace-back frames (file:line:function only); message built from codes and ids, never values |
| `audit` | on access to restricted data | JSON `true` (else field omitted) |

Extra fields allowed (everything else is DROPPED by the logger and its names are listed in field `dropped_fields`): `event_type`, `event_id`, `topic`, `subscription`, `attempt`, `delivery_count`, `agent`, `run_id`, `task_id`, `tool`, `rule`, `deployment`, `tokens_in`, `tokens_out`, `kind`, `target`, `via`, `action`, `outcome`, `reason`, `resource_type`, `resource_id`, `appointment_id`, `encounter_id`, `order_id`, `result_id`, `alert_id`, `admission_id`, `invoice_id`, `notification_id`, `department`, `channel`, `count`, `after_hours`, `actor_role`, `source_ip` (only on events `access.denied`, `auth.login.failed`, `auth.token.rejected`, `audit.*`). `patient_id` and every key of `FORBIDDEN_KEYS` (13.2) are dropped.

JSON examples (one per level; fields in schema order):

```
{"ts":"2026-12-17T09:14:22.314Z","level":"DEBUG","service":"appointment-service","event":"http.request","trace_id":"8f2c0a5de1b94c37a1d2e3f4b5c6d7e8","correlation_id":"c-8f2c1a09b7d4","user_role":"patient","operation":"GET /v1/appointments/{appointment_id}","duration_ms":9,"status":200}
{"ts":"2026-12-17T09:14:22.529Z","level":"INFO","service":"appointment-service","event":"appointment.booked","trace_id":"8f2c0a5de1b94c37a1d2e3f4b5c6d7e8","correlation_id":"c-8f2c1a09b7d4","patient_ref":"p_7f3a91c20b4e","user_role":"patient","operation":"POST /v1/appointments","duration_ms":212,"status":201,"appointment_id":"A-1021","department":"DEP-02","channel":"agent"}
{"ts":"2026-12-17T09:15:01.002Z","level":"WARNING","service":"emr-service","event":"access.denied","trace_id":"3b1d...e0","correlation_id":"c-41aa90c2e7f1","patient_ref":"p_9c1e55a0d3b2","user_role":"patient","operation":"GET /v1/encounters/{encounter_id}","status":403,"error_code":"AUTH_FORBIDDEN","audit":true,"action":"deny","resource_type":"encounter","reason":"forbidden_scope","source_ip":"203.0.113.7"}
{"ts":"2026-12-17T09:16:40.118Z","level":"ERROR","service":"lab-service","event":"event.dead_lettered","trace_id":"5d7e...a1","correlation_id":"c-2210ff7a3b9c","operation":"consume LabOrdered","status":"dead_lettered","error_code":"EVENT_DEAD_LETTER","exception":"EventDeadLetterError: schema violation at data.tests (lab_service/consumers.py:58:handle)","event_type":"LabOrdered","event_id":"f3b1c2","delivery_count":1}
{"ts":"2026-12-17T09:17:03.870Z","level":"CRITICAL","service":"identity-service","event":"config.invalid","trace_id":"00000000000000000000000000000000","correlation_id":"c-boot00000000","status":"startup_failed","error_code":"CONFIG_ERROR","exception":"ConfigError: missing required keys: JWT_PRIVATE_KEY_SECRET"}
```

Startup lines (no request) use correlation id `c-boot` + 8 hex.

### 4.2 Event-name catalogue (what each component logs)

Common to ALL components (template, `common`): `service.started` (INFO), `service.stopping` (INFO), `config.invalid` (CRITICAL), `http.request` (DEBUG for 2xx/3xx, INFO for 4xx, ERROR for 5xx; 2xx sampled by `LOG_SAMPLE_HTTP` default 1.0 locally and 0.1 in Azure; WARNING+ never sampled), `error.raised` (ERROR, with `error_code`, `exception`), `access.denied` (WARNING, `audit=true`), `auth.failed` (WARNING; token missing/invalid/expired, with `reason`), `circuit.open` (WARNING, `target`), `circuit.closed` (INFO), `ready.failed` (WARNING, check name in `reason`), `idempotent.replay` (INFO), `failed_work.created` (WARNING, `kind`, `error_code`), `failed_work.redriven`, `failed_work.discarded` (INFO, audit=true), `audit.read`, `audit.write` (INFO, `audit=true`; one per audit row, D18), and for components with outbox/consumers: `outbox.publish_failed` (WARNING, `attempt`), `event.published` (DEBUG), `event.consumed` (INFO), `event.duplicate` (INFO), `event.dead_lettered` (ERROR), `scheduler.tick` (DEBUG).

| Component | Domain events (INFO unless noted) |
|---|---|
| identity-service | `auth.login.succeeded` (audit), `auth.login.failed` (WARNING, audit, `reason`, `source_ip`), `auth.token.issued` (audit, role/scope names only), `auth.token.rejected` (WARNING, audit, `reason`, `source_ip`), `user.created`, `user.role_changed` (audit) |
| patient-service | `patient.registered`, `patient.updated`, `patient.duplicate_detected` (INFO, 409 `DUPLICATE_PATIENT`), `patient.consent_recorded` |
| doctor-staff-service | `slot.created`, `slot.blocked`, `availability.updated`, `slot.mirrored` |
| appointment-service | `appointment.booked`, `appointment.conflict` (INFO, 409), `appointment.rescheduled`, `appointment.cancelled`, `appointment.checked_in`, `appointment.consultation_started` (`duration_ms` = OPD wait), `appointment.noshow`, `waitlist.offered` |
| emr-service | `encounter.opened`, `encounter.closed`, `note.amended`, `lab_order.created`, `prescription.issued`, `draft.saved`, `lab_result.copied` (`result_id`; SLO-004), `admission.linked` |
| lab-service | `lab.result.entered` (`result_id`, `order_id`), `critical_alert.detected` (WARNING, `alert_id`; SLO-005), `critical_alert.acknowledged` (`alert_id`, `actor_role`), `critical_alert.late` (ERROR, `alert_id`), `lab.sample.collected` |
| pharmacy-service | `verification.decided` (`outcome` approve/override), `dispense.completed`, `stock.low` (WARNING) |
| billing-service | `charge.added`, `charges.voided`, `invoice.generated` (`invoice_id`, `kind`=`opd`/`ipd` in `status`), `payment.received`, `claim.prechecked`, `claim.submitted` |
| bed-ward-service | `patient.admitted`, `patient.transferred`, `patient.discharged`, `admission.cancelled` |
| notification-service | `reminder.scheduled`, `reminder.cancelled`, `notification.sent`, `notification.delivered` (`alert_id` when a critical alert; `notification_id`; SLO-005), `notification.failed` (WARNING, `attempt`) |
| orchestrator | `chat.received` (no text; `intent`-less), `run.started`, `agent.run.completed` (`agent`, `status`), `guardrail.blocked` (WARNING, `rule`), `approval.created` (`task_id`, `agent`), `approval.decided`, `approval.expired` (WARNING), `brief.generated`, `surge.detected` (WARNING), `inbox.stored` |
| 7 agents | `agent.run.completed` (`agent`, `status`, `duration_ms`), `guardrail.blocked` (WARNING, `rule`), `llm.failed` (WARNING, `reason`=code), `rag.empty` (INFO, `hits`=0 as `count`) |
| 7 MCP servers | `tool.called` (`tool`, `agent` from `X-Agent-Name`, `status`), `tool.denied` (WARNING, `reason` = `tool_not_allowed`/`role_denied`/`forbidden_scope`; `audit=true`) |

### 4.3 Audit rules

- `audit=true` ONLY on: `audit.read`, `audit.write`, `access.denied`, `auth.login.*`, `auth.token.*`, `failed_work.redriven|discarded`, `tool.denied`. Every restricted read/write (D18 `common.audit.record()`) emits exactly one such line in the same request, with `action` (`read`/`write`/`deny`), `resource_type`, `resource_id`, `via` (agent or absent), `outcome` (`ok`/`denied`), `after_hours` (boolean, computed from `WORKING_HOURS_START/END` in `HOSPITAL_TZ`), `user_role` and `patient_ref` where applicable. No other field carrying data.
- The authoritative audit store is the `audit_log` table (D18, administrator-only `GET /v1/audit`). The log lines are the dashboard/alert feed; they reach `AppTraces` with `Properties.audit = true` and are queried with `tostring(Properties.audit) =~ 'true'`.
- Every 401/403 decision: log event (`auth.failed` for 401, `access.denied` for 403), audit row (`action=deny`, 403 only), metric `sh.auth.failures`, span status ERROR with `error.code`.

### 4.4 Level rules

DEBUG: per-request lines for successful reads (off in Azure). INFO: business events and 4xx request lines. WARNING: handled anomalies (409 conflicts counted as INFO, not WARNING; 403/401, retries, circuit open, failed notification attempt, guardrail block, critical alert detected). ERROR: failed operation with `error_code`, dead-letter, 5xx. CRITICAL: cannot start / `CONFIG_ERROR`. Messages and exception text never contain request bodies, SQL values, tokens, passwords, headers.

### 4.5 Privacy rules and the CI/telemetry privacy test

Forbidden in logs, span attributes, metric dimensions, exception messages: names, phone numbers, e-mail addresses, postal addresses, insurance ids, free-text notes, lab values, full prompts and responses, tokens, passwords, secrets, `patient_id`. Allowed identifiers: `patient_ref`, appointment/encounter/order/result/alert/invoice/admission/notification/task/event ids, role names, error codes.

Enforcement (defence in depth): (1) the logger drops unknown/forbidden keys; (2) `scrub()` redacts phone-like (`\+?\d[\d\s-]{7,}\d`), e-mail and bearer-token patterns in the `exception` text; (3) the telemetry privacy span/log processor (13.1) removes forbidden attribute keys, masks path segments containing digits as `{id}` in `url.*`/`http.target`, and reduces `db.statement` to its first keyword; (4) tests:

| Test (id `OBS-0xx`) | What it does |
|---|---|
| unit, no Azure | logs, spans and metric points captured in memory while the 5 canaries of `data/canaries.json` (D32: names, phones, note strings) are sent as request fields through register patient, book, add note, enter lab value: the concatenated captured telemetry contains none of them |
| `@pytest.mark.azure` (live) | after a seeded flow, runs `AppTraces`, `AppRequests`, `AppDependencies`, `AppMetrics`, `AppExceptions`, `ContainerAppConsoleLogs_CL` searches (`search "<canary>"` over the last 1 h) for each canary: zero rows. Maps to acceptance T9 / `TST-009` |
| quality gate | static check: no `logger.*` call passes a key of `FORBIDDEN_KEYS`; no f-string with a request model attribute named `name`, `phone`, `notes` in `common`-using code |

## 5. Error taxonomy (spec 7.9)

### 5.1 Typed exceptions (`common/errors.py`)

Base `SHError(Exception)` with class attributes `code: str`, `http_status: int`, `retryable: bool`, `alert: str` (`no`/`sustained`/`spike`/`always`) and instance fields `message: str`, `detail: dict` (ids/codes only). Subclasses (name -> code): `ValidationError` -> `VALIDATION_ERROR`; `NotFoundError` -> `NOT_FOUND`; `ConflictError` -> `DB_CONFLICT`; `IdempotencyKeyReusedError` -> `IDEMPOTENCY_KEY_REUSED`; `AuthInvalidError` -> `AUTH_INVALID`; `AuthForbiddenError` -> `AUTH_FORBIDDEN`; `DependencyTimeoutError` -> `DEP_TIMEOUT`; `DependencyUnavailableError` -> `DEP_UNAVAILABLE`; `DatabaseError` -> `DB_ERROR`; `EventPublishError` -> `EVENT_PUBLISH_FAILED`; `EventDeadLetterError` -> `EVENT_DEAD_LETTER`; `EventSchemaError` -> `EVENT_SCHEMA_INVALID`; `LLMRateLimitError` -> `LLM_RATE_LIMIT`; `LLMTimeoutError` -> `LLM_TIMEOUT`; `LLMFilteredError` -> `LLM_FILTERED`; `GuardrailBlockedError` -> `GUARDRAIL_BLOCKED`; `ApprovalExpiredError` -> `APPROVAL_EXPIRED`; `ConfigError` -> `CONFIG_ERROR`; `InternalError` -> `INTERNAL_ERROR`. Domain codes of 02 section 0.6 not listed above (`INVALID_STATE`, `SLOT_NOT_AVAILABLE`, `DUPLICATE_PATIENT`, `BED_OCCUPIED`, `ADMISSION_NOT_CANCELLABLE`, `INSUFFICIENT_STOCK` = 409; `RULE_VIOLATION` = 422; `METHOD_NOT_ALLOWED` 405, `PAYLOAD_TOO_LARGE` 413, `RATE_LIMITED` 429 raised by the gateway/framework) are raised with `ConflictError(code=...)` / `RuleViolationError` (code `RULE_VIOLATION`, 422): same retry/alert flags as their base (no retry, no alert).

### 5.2 Error code table (HTTP statuses match 02 section 0.6)

Domain codes of 02 0.6 (see 5.1) are not repeated: retry `no`, alert `no`. `Alert?`: `no` never; `sustained` = covered by ALR-002 (failure rate) or the named alert when it persists; `spike` = spec "on spike" (ALR-010/ALR-011); `always` = alert on any occurrence. The error catalogue file is generated from this table.

| Code | HTTP | Class | Example cause | Retry? | Alert? | Signal |
|---|---|---|---|---|---|---|
| `VALIDATION_ERROR` | 400 | `ValidationError` | invalid input, missing `Idempotency-Key` | no | no | - |
| `NOT_FOUND` | 404 | `NotFoundError` | unknown id (or id of another patient: 404 is never used for scope denial, that is 403) | no | no | - |
| `DB_CONFLICT` | 409 | `ConflictError` | concurrent booking of the same slot (unique violation), optimistic-lock miss | no (return 409) | no | metric `sh.appointments.booked` absent; log `appointment.conflict` |
| `IDEMPOTENCY_KEY_REUSED` | 422 | `IdempotencyKeyReusedError` | same key, different body (D25) | no | no | - |
| `AUTH_INVALID` | 401 | `AuthInvalidError` | missing/expired/forged token, wrong audience, bad gateway key | no | spike (security) | `sh.auth.failures`, ALR-011 |
| `AUTH_FORBIDDEN` | 403 | `AuthForbiddenError` | role lacks permission, patient scope, service scope | no | spike (security) | `sh.auth.failures`, `access.denied`, audit row, ALR-011 |
| `DEP_TIMEOUT` | 504 | `DependencyTimeoutError` | downstream slow (after retries) | yes: backoff + circuit breaker (D41) | sustained | ALR-002 |
| `DEP_UNAVAILABLE` | 503 | `DependencyUnavailableError` | downstream down, circuit open | yes: backoff + breaker | sustained | ALR-002, `circuit.open` |
| `DB_ERROR` | 500 | `DatabaseError` | connection failure, pool exhausted | connection: yes (client retry on idempotent calls) | sustained | ALR-008 |
| `EVENT_PUBLISH_FAILED` | - (never returned to a caller; request already committed) | `EventPublishError` | Service Bus unavailable; relay keeps row pending | yes, relay retries every `OUTBOX_POLL_MS` | yes (via backlog) | `sh.outbox.pending`, ALR-005 |
| `EVENT_DEAD_LETTER` | - | `EventDeadLetterError` | poison message; delivery count reached `EVENT_MAX_DELIVERY` | yes (redelivery) then dead-letter | yes | `sh.events.dead_lettered`, ALR-004 |
| `EVENT_SCHEMA_INVALID` | - | `EventSchemaError` | malformed envelope or schema violation (permanent: dead-letter at once, D19) | no | yes | ALR-004 |
| `LLM_RATE_LIMIT` | 429 (chat: friendly 200 body, 02 11.1) | `LLMRateLimitError` | Azure OpenAI 429 | yes, backoff (2 retries, D41) | sustained | `sh.llm.errors{429}`, ALR-009 |
| `LLM_TIMEOUT` | 504 (chat: friendly 200 body) | `LLMTimeoutError` | slow model response (> `LLM_TIMEOUT_SEC`) | yes, backoff | sustained | `sh.llm.errors{timeout}`, ALR-009 |
| `LLM_FILTERED` | 422 (chat: friendly 200 body) | `LLMFilteredError` | provider content filter | no | spike | `sh.llm.errors{filter}` |
| `GUARDRAIL_BLOCKED` | 422 (chat: 200 body, 02 11.1; rule id in `detail`) | `GuardrailBlockedError` | safety rule stopped output or action | no | spike | `sh.agent.guardrail_blocks`, ALR-010 |
| `APPROVAL_EXPIRED` | 409 | `ApprovalExpiredError` | human did not decide within `APPROVAL_TIMEOUT_MIN` | no: escalate (message to administrator), `failed_work` re-drive creates a new task | sustained | `sh.agent.approvals{expired}` |
| `CONFIG_ERROR` | 500 / process exit | `ConfigError` | missing configuration or secret | no | always (critical) | CRITICAL log `config.invalid`, restarts ALR-007 |
| `INTERNAL_ERROR` | 500 | `InternalError` | unexpected exception (mapped by the catch-all handler) | no | sustained | ALR-002, `AppExceptions` |

Error body (D42, 02): `{"error":{"code":"<CODE>","message":"<safe text>","correlation_id":"<id>"}}`. Friendly agent errors use the same body with an end-user message from a fixed table (no exception text).

### 5.3 Recording and propagation rules

| Where | Rule |
|---|---|
| active span | `common.telemetry.record_error(exc, code)`: `span.record_exception(exc)` (exception event, message scrubbed), `span.set_status(ERROR)`, attributes `error.code`, `error.retryable` |
| log | one `error.raised` line at the point the error leaves the component (handler or catch-all), level ERROR for 5xx / WARNING for 4xx, fields `error_code`, `exception`, `status`; handlers deeper in the stack do not re-log |
| exception handlers | `register_exception_handlers(app)` maps `SHError` -> body above with `http_status`; `RequestValidationError` -> `VALIDATION_ERROR` 400 with field names only (no values); `Exception` -> `INTERNAL_ERROR` 500; unique-violation (`IntegrityError`) -> `DB_CONFLICT` 409; `OperationalError`/pool errors -> `DB_ERROR` 500; httpx timeout/connect errors -> `DEP_TIMEOUT` / `DEP_UNAVAILABLE` |
| App Insights Failures view | `AppExceptions.Properties.error_code` is set (exception telemetry carries the attribute `error.code`), so the Failures blade and QRY-001/QRY-010 group by code |
| metrics | `sh.auth.failures` for 401/403; `sh.events.dead_lettered`; `sh.llm.errors`; `sh.agent.runs{failed}`; the rest is derived from `AppRequests.ResultCode` |

### 5.4 failed_work conventions (D19)

| Item | Rule |
|---|---|
| table | `failed_work`: id, kind (`event`/`notification`/`approval`/`job`), ref (event_id, notification_id, task_id, job name), error_code, detail (codes/ids, no PII), envelope_json (kind `event` only), attempts, status (`failed`/`resolved`/`discarded`), created_at, resolved_at |
| when written | consumer: BEFORE dead-lettering, in its own transaction (kind `event`, `error_code` `EVENT_DEAD_LETTER` or `EVENT_SCHEMA_INVALID`); notification: after `NOTIFY_MAX_ATTEMPTS` (kind `notification`, `DEP_UNAVAILABLE`/`DEP_TIMEOUT`); orchestrator: on approval expiry (kind `approval`, `APPROVAL_EXPIRED`); relay: outbox row with `attempts >= 10` (kind `event`, `EVENT_PUBLISH_FAILED`); schedulers: job crash (kind `job`) |
| telemetry on write | log `failed_work.created` WARNING, gauge `sh.failed_work.open` increases, span attribute `failed_work_id` on the active span |
| re-drive | `POST /v1/admin/failed-work/{id}/redrive` (administrator, sre): re-runs the original operation from the stored envelope/ref through the same idempotent handler; success -> `resolved` (+ log `failed_work.redriven`, audit); failure -> stays `failed`, `attempts+1`. Malformed (`EVENT_SCHEMA_INVALID`) rows cannot be re-driven (400 `VALIDATION_ERROR`): only `discard` with a reason (log `failed_work.discarded`, audit) |
| list | `GET /v1/admin/failed-work` never returns the payload |

## 6. Health model (spec 4.4, D47)

| Endpoint | Behaviour |
|---|---|
| `GET /health` (liveness, also startup) | no dependency access; 200 `{"status":"ok","service":"<SERVICE_NAME>"}` as long as the event loop answers |
| `GET /ready` | runs the component's checks (below) concurrently with a 2 s timeout each; all ok -> 200 `{"status":"ready","checks":{"database":"ok","service_bus":"ok"}}`; any failure -> 503 `{"status":"not_ready","checks":{"database":"ok","service_bus":"fail"}}` (check names and `ok`/`fail` only, no error text; the failing check is logged as `ready.failed`) |

Both are unauthenticated and exempt from the gateway-key check; neither is routed by APIM (6.4 of 01). Probes: startup `/health` period 5 s failure threshold 30; liveness `/health` period 10 s failure threshold 3; readiness `/ready` period 10 s failure threshold 3 (01 6.2).

| Component | `/ready` checks (names in order) |
|---|---|
| identity | `database`, `key_vault` (read the JWT private-key secret name metadata, cached 60 s) |
| patient | `database`, `service_bus` (relay: last publish/idle-ok within 60 s or connection test cached 30 s) |
| doctor_staff | `database`, `service_bus` (consumer: last receive success within 60 s) |
| appointment, bed_ward | `database`, `service_bus` (relay) |
| emr, lab, pharmacy | `database`, `service_bus` (relay + consumer) |
| billing | `database`, `service_bus`, `blob_storage` (container exists, cached 60 s) |
| notification | `database`, `service_bus` (consumer) |
| orchestrator | `database`, `service_bus` (7 agent consumers), `checkpointer` (`SELECT 1` on the checkpoint tables) |
| 7 MCP servers, 7 agents | `jwks` (JWKS cached or fetchable), `config` (all required env present) |

## 7. Dashboards (spec 7.6)

Six workbooks, files `monitoring/workbooks/0N-<slug>.json`. Common parameters (top of every workbook): `TimeRange` (time range picker, default 24 h; options 1 h, 6 h, 24 h, 7 d, 30 d), `Service` (multi-select of the 25 component names, default All = empty), `Bin` (derived: `5m` for <= 6 h, `1h` for <= 24 h, else `1d`). Data sources: `QRY-nnn` = saved query file of section 8 (run against the Log Analytics workspace); `M(<metric>,<agg>,<split>)` = the generic metric query of 8.3; `PM(<metric>)` = Azure Monitor platform metric chart (resource type in brackets). Panel ids are `D<n>-P<nn>`. Redis is not used (D6): the spec's "Redis hit rate" panel is intentionally omitted (recorded in the design note).

| # | Workbook file | Audience | Spec name |
|---|---|---|---|
| 1 | `01-platform-health.json` | SRE, on-call | Platform and Service Health |
| 2 | `02-api-dependency.json` | Engineers | API and Dependency Performance |
| 3 | `03-clinical-operations.json` | Administrator, managers | Clinical Operations |
| 4 | `04-messaging-workflow.json` | Engineers, SRE | Messaging and Workflow |
| 5 | `05-agents-llm.json` | Tech lead, AI engineers | Agents and LLM |
| 6 | `06-security-audit.json` | Security, compliance | Security and Audit |

| Panel | Required panel (spec) | Source | Visualisation |
|---|---|---|---|
| D1-P01 | Replicas and restarts per service | `PM(Replicas)`, `PM(RestartCount)` [containerApps], split by app | line + bar (restarts) |
| D1-P02 | CPU and memory | `PM(UsageNanoCores)` as percent of the CPU limit, `PM(WorkingSetBytes)` [containerApps], split by app | two line charts |
| D1-P03 | Request rate, failure rate, p95 latency per service | QRY-001 (failure rate), QRY-002 (p95), rate = `AppRequests` count by `AppRoleName` | 3 time charts |
| D1-P04 | Availability tests | QRY-031 (SLO-001 series) | tiles per test + location grid |
| D1-P05 | Application map | link button to the Application Insights "Application map" blade (`__APPI_ID__`) | link |
| D1-P06 | Deployment revision | QRY-020 | grid (app, revision, first seen, last seen) |
| D1-P07 | SLO tiles | QRY-031..QRY-039 via `monitoring/slo.json` (section 10) | 9 tiles: value, target, status colour, error budget left |
| D2-P01 | Top slow operations | QRY-010 | bar (p95) + grid |
| D2-P02 | Error codes by operation | QRY-021 | stacked bar by `error_code` |
| D2-P03 | Database query duration and connections | QRY-022, `PM(active_connections)`, `PM(cpu_percent)` [PostgreSQL] | line charts |
| D2-P04 | Outbound dependency failures | QRY-023 | grid + time chart by target |
| D2-P05 | Circuit-breaker events | QRY-024 | time chart + grid (service, target) |
| D3-P01 | Appointments booked by channel | `M(sh.appointments.booked,sum,channel)` | stacked time chart |
| D3-P02 | No-show rate | QRY-025 | bar by department + tile |
| D3-P03 | OPD wait time by department | `M(sh.opd.wait_ms,avg,department)`, `max` | bar per department |
| D3-P04 | Lab turnaround | `M(sh.lab.turnaround_ms,avg,test_group)`, `max` | bar per test_group |
| D3-P05 | Critical alerts and acknowledgement time | `M(sh.lab.critical_alerts,sum,status)` + QRY-015 (p50/p95 seconds) | stacked bars + tiles |
| D3-P06 | Bed occupancy by ward | `M(sh.beds.occupancy_ratio,last,ward)` | bar 0-1, threshold line 0.85 (`SURGE_OCCUPANCY_RATIO`) |
| D3-P07 | Stock alerts | `M(sh.pharmacy.stock_low,sum,category)` + QRY-026 | bar + grid |
| D4-P01 | Active and dead-letter messages per subscription | `PM(ActiveMessages)`, `PM(DeadletteredMessages)` [Service Bus] split by `EntityName`; QRY-006 | line, grid |
| D4-P02 | Oldest message age | QRY-019 | line per subscription, threshold line 120 s |
| D4-P03 | Publish versus consume rate | QRY-018 | two lines by `event_type` |
| D4-P04 | Event end-to-end latency | `M(sh.events.latency_ms,avg,event_type)`, `max` | bar + line |
| D4-P05 | Outbox backlog | QRY-013 | line per producer + tiles (pending, oldest age) |
| D4-P06 | Saga progress for admissions | QRY-011 | grid: one row per `c-adm-*` id, one column per stage |
| D4-P07 | Failed work and duplicates | QRY-014, `M(sh.events.duplicates,sum,event_type)` | tiles + grid |
| D4-P08 | SLO tiles | QRY-034, QRY-035, QRY-036 (SLO-004, SLO-005, SLO-006) | tiles |
| D5-P01 | Runs by agent and status | QRY-004 | stacked bar |
| D5-P02 | Duration p50 and p95 | QRY-029 | line per agent |
| D5-P03 | Guardrail blocks by rule | `M(sh.agent.guardrail_blocks,sum,rule)` | bar + trend |
| D5-P04 | Approvals and approval wait | `M(sh.agent.approvals,sum,outcome)`, `M(sh.agent.approval_wait_ms,avg,agent)`, QRY-012 (waiting now) | stacked bars + grid |
| D5-P05 | Tokens and estimated cost per agent and per day | QRY-016 | stacked column per day, tile (today vs `DAILY_TOKEN_BUDGET`) |
| D5-P06 | Model latency and 429 rate | QRY-028 | p95 line + 429-rate line |
| D5-P07 | RAG latency and empty-result rate | QRY-027 | line + tile |
| D6-P01 | Failed logins and token errors | QRY-017 (by `reason`), QRY-030 (gateway 401/413/429 by caller) | stacked bar + grid |
| D6-P02 | 403 by role and service | QRY-005 | bar by role, split by service |
| D6-P03 | Access to restricted records by role | QRY-040 | stacked bar by `user_role` and `resource_type` |
| D6-P04 | After-hours access | QRY-041 | time chart + grid |
| D6-P05 | Unusual access volume | QRY-042 | grid of flagged roles/hours |
| D6-P06 | Audit-event volume | QRY-043 | time chart by component |

Workbook 06 is deployed with Workbook Reader granted only to the security/compliance principals (12.2). The `.kql` files are standalone runnable; the workbook generator replaces the first two lines of each (`let range`, `let svc`) with the `TimeRange` and `Service` parameters.

## 8. Query pack (spec 7.10 + own)

### 8.1 Conventions

Every file starts with exactly these two lines (so workbooks can parameterise them); services are filtered with `svc`:

```
let range = 24h;
let svc = dynamic([]);   // empty = all services
```

Tables are the workspace-based Application Insights tables (`AppRequests`, `AppDependencies`, `AppTraces`, `AppMetrics`, `AppExceptions`, `AppAvailabilityResults`), `AzureMetrics`. Column names follow the current schema; confirm them once in the Logs blade and fix the file if the workspace differs (spec 7.10 note); `harness/verify_azure.py query <id>` runs a query with `take 1` and reports schema errors. `Properties` is dynamic: custom dimensions are read with `tostring(Properties.<key>)`. `AppRoleName` = `SERVICE_NAME`. Failed request = `Success == false` = HTTP 5xx or unhandled exception (4xx are not failures). Log events are filtered with `Message == '<event name>'` (the logger sets `Message` = event, 4.1). Reference queries are QRY-001..006 (spec 7.10 order); own queries start at QRY-010 (01 section 7); SLO queries are QRY-031..039 (section 10).

### 8.2 Queries (file name = `QRY-NNN-<slug>.kql`)

QRY-001 `failure-rate` - failure rate per service (ref 1); D1-P03. AppRequests.
```
let range = 24h;
let svc = dynamic([]);
AppRequests
| where TimeGenerated > ago(range) and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize total = count(), failed = countif(Success == false) by bin(TimeGenerated, 15m), AppRoleName
| extend failure_rate = todouble(failed) / total
| render timechart
```

QRY-002 `p95-latency-by-operation` (ref 2); D1-P03. AppRequests.
```
let range = 6h;
let svc = dynamic([]);
AppRequests
| where TimeGenerated > ago(range) and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize p95_ms = percentile(DurationMs, 95), calls = count() by AppRoleName, Name
| top 15 by p95_ms desc
```

QRY-003 `follow-correlation` (ref 3); the id is the workbook text parameter `CorrelationId`. AppTraces.
```
let range = 24h;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and tostring(Properties.correlation_id) == 'c-8841'
| project TimeGenerated, AppRoleName, SeverityLevel, Message
| order by TimeGenerated asc
```

QRY-004 `agent-runs-blocks-approvals` (ref 4); D5-P01. AppMetrics.
```
let range = 24h;
let svc = dynamic([]);
AppMetrics
| where TimeGenerated > ago(range) and Name in ('sh.agent.runs', 'sh.agent.guardrail_blocks', 'sh.agent.approvals')
| summarize total = sum(Sum) by Name, agent = tostring(Properties.agent), detail = coalesce(tostring(Properties.status), tostring(Properties.outcome), tostring(Properties.rule)), bin(TimeGenerated, 1h)
```

QRY-005 `forbidden-by-role` (ref 5); D6-P02. AppTraces.
```
let range = 24h;
let svc = dynamic([]);
AppTraces
| where Message == 'access.denied' and TimeGenerated > ago(range) and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize attempts = count() by user_role = tostring(Properties.user_role), AppRoleName
| order by attempts desc
```

QRY-006 `servicebus-deadletter` (ref 6; needs the `diag` step); D4-P01. AzureMetrics.
```
let range = 24h;
let svc = dynamic([]);
AzureMetrics
| where TimeGenerated > ago(range) and ResourceProvider == 'MICROSOFT.SERVICEBUS' and MetricName == 'DeadletteredMessages'
| summarize max_dead = max(Maximum) by bin(TimeGenerated, 5m), Resource
```

QRY-010 `slowest-endpoints` - p50/p95/p99 per endpoint, calls >= 5; D2-P01. AppRequests.
```
let range = 6h;
let svc = dynamic([]);
AppRequests
| where TimeGenerated > ago(range) and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize p50 = percentile(DurationMs, 50), p95 = percentile(DurationMs, 95), p99 = percentile(DurationMs, 99), calls = count() by AppRoleName, Name
| where calls >= 5
| top 20 by p95 desc
```

QRY-011 `saga-progress` - admission-to-invoice stages per `c-adm-*` correlation id (D43); D4-P06. AppTraces.
```
let range = 7d;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and tostring(Properties.correlation_id) startswith 'c-adm-'
| extend cid = tostring(Properties.correlation_id), et = tostring(Properties.event_type), ag = tostring(Properties.agent)
| extend stage = case(Message == 'patient.admitted', '1_admitted',
    Message == 'event.consumed' and et == 'PatientAdmitted' and AppRoleName == 'billing-service', '2_ledger_opened',
    Message == 'patient.discharged', '3_discharged',
    Message == 'invoice.generated', '4_invoice',
    Message == 'agent.run.completed' and ag == 'billing_insurance', '5_precheck_explained',
    Message == 'notification.delivered', '6_patient_notified', '')
| where stage != ''
| summarize at = min(TimeGenerated) by cid, stage
| evaluate pivot(stage, min(at))
```

QRY-012 `approvals-waiting` - approval tasks created and not yet decided/expired, per agent; D5-P04. AppTraces.
```
let range = 24h;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and Message in ('approval.created', 'approval.decided', 'approval.expired')
| extend task = tostring(Properties.task_id), agent = tostring(Properties.agent)
| summarize created = min(iff(Message == 'approval.created', TimeGenerated, datetime(null))), closed = max(iff(Message != 'approval.created', TimeGenerated, datetime(null))) by task, agent
| where isnull(closed)
| extend waiting_min = datetime_diff('minute', now(), created)
| summarize waiting = count(), oldest_min = max(waiting_min) by agent
```

QRY-013 `outbox-backlog` - pending rows and oldest age per producer (X01, X02); D4-P05. AppMetrics.
```
let range = 6h;
let svc = dynamic([]);
AppMetrics
| where TimeGenerated > ago(range) and Name in ('sh.outbox.pending', 'sh.outbox.oldest_age_s')
| summarize v = max(Sum / ItemCount) by Name, bin(TimeGenerated, 5m), service = tostring(Properties.service)
```

QRY-014 `failed-work-open` - open failed_work per service and kind (latest gauge value); D4-P07. AppMetrics.
```
let range = 24h;
let svc = dynamic([]);
AppMetrics
| where TimeGenerated > ago(range) and Name == 'sh.failed_work.open'
| summarize arg_max(TimeGenerated, Sum, ItemCount) by service = tostring(Properties.service), kind = tostring(Properties.kind)
| project service, kind, open = Sum / ItemCount, TimeGenerated
| where open > 0
```

QRY-015 `critical-ack-time` - seconds from detection to acknowledgement per alert; D3-P05. AppTraces.
```
let range = 7d;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and Message in ('critical_alert.detected', 'critical_alert.acknowledged')
| extend alert = tostring(Properties.alert_id)
| summarize det = min(iff(Message == 'critical_alert.detected', TimeGenerated, datetime(null))), ack = min(iff(Message == 'critical_alert.acknowledged', TimeGenerated, datetime(null))) by alert
| where isnotnull(det) and isnotnull(ack)
| extend ack_s = datetime_diff('second', ack, det)
| summarize p50 = percentile(ack_s, 50), p95 = percentile(ack_s, 95), alerts = count()
```

QRY-016 `token-cost-by-agent-day` - tokens and estimated cost per agent per day (prices from env via tokens); D5-P05. AppMetrics.
```
let range = 7d;
let svc = dynamic([]);
let price = datatable(kind: string, per1k: real) ['prompt', __PRICE_PROMPT_PER_1K__, 'completion', __PRICE_COMPLETION_PER_1K__, 'embedding', __PRICE_EMBED_PER_1K__];
AppMetrics
| where TimeGenerated > ago(range) and Name == 'sh.llm.tokens'
| extend agent = tostring(Properties.agent), kind = tostring(Properties.kind)
| summarize tokens = sum(Sum) by agent, kind, day = bin(TimeGenerated, 1d)
| lookup price on kind
| extend est_cost = tokens / 1000.0 * per1k
| summarize tokens = sum(tokens), est_cost = sum(est_cost) by agent, day
```

QRY-017 `auth-failures-by-reason` - `sh.auth.failures` by reason and service; D6-P01. AppMetrics.
```
let range = 24h;
let svc = dynamic([]);
AppMetrics
| where TimeGenerated > ago(range) and Name == 'sh.auth.failures'
| summarize failures = sum(Sum) by reason = tostring(Properties.reason), service = tostring(Properties.service), bin(TimeGenerated, 1h)
```

QRY-018 `events-published-vs-consumed` - publish versus consume rate; D4-P03. AppMetrics.
```
let range = 24h;
let svc = dynamic([]);
AppMetrics
| where TimeGenerated > ago(range) and Name in ('sh.events.published', 'sh.events.consumed')
| summarize n = sum(Sum) by Name, event_type = tostring(Properties.event_type), bin(TimeGenerated, 15m)
| render timechart
```

QRY-019 `oldest-message-age` - seconds per subscription (X04); D4-P02. AppMetrics.
```
let range = 6h;
let svc = dynamic([]);
AppMetrics
| where TimeGenerated > ago(range) and Name == 'sh.events.oldest_age_s'
| summarize age_s = max(Sum / ItemCount) by bin(TimeGenerated, 1m), sub = strcat(tostring(Properties.topic), '/', tostring(Properties.subscription))
| render timechart
```

QRY-020 `deployment-revision` - revision per app from the replica name (`<app>--g<sha7>-<hash>-<id>`); D1-P06. AppRequests.
```
let range = 24h;
let svc = dynamic([]);
AppRequests
| where TimeGenerated > ago(range) and (array_length(svc) == 0 or AppRoleName in (svc))
| extend revision = extract(@'^(.+?--[^-]+)', 1, AppRoleInstance)
| summarize first_seen = min(TimeGenerated), last_seen = max(TimeGenerated), requests = count() by AppRoleName, revision
| order by AppRoleName asc, first_seen desc
```

QRY-021 `error-codes-by-operation` - exception count by operation and `error_code` (5.3); D2-P02. AppExceptions.
```
let range = 24h;
let svc = dynamic([]);
AppExceptions
| where TimeGenerated > ago(range) and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize n = count() by AppRoleName, operation = OperationName, error_code = coalesce(tostring(Properties['error.code']), tostring(Properties.error_code), 'INTERNAL_ERROR')
| order by n desc
```

QRY-022 `db-query-duration` - `db.query` duration per service; D2-P03. AppDependencies.
```
let range = 6h;
let svc = dynamic([]);
AppDependencies
| where TimeGenerated > ago(range) and Type has_any ('postgres', 'SQL') and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize p50 = percentile(DurationMs, 50), p95 = percentile(DurationMs, 95), calls = count() by AppRoleName, bin(TimeGenerated, 15m)
```

QRY-023 `dependency-failures` - outbound HTTP dependency failures; D2-P04. AppDependencies.
```
let range = 24h;
let svc = dynamic([]);
AppDependencies
| where TimeGenerated > ago(range) and Type == 'HTTP' and Success == false and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize failures = count() by AppRoleName, Target, ResultCode, bin(TimeGenerated, 15m)
```

QRY-024 `circuit-breaker-events` - circuit opens; D2-P05. AppTraces.
```
let range = 24h;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and Message == 'circuit.open' and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize opens = count() by AppRoleName, target = tostring(Properties.target), bin(TimeGenerated, 15m)
```

QRY-025 `noshow-rate` - no-show rate by department; D3-P02. AppMetrics.
```
let range = 7d;
let svc = dynamic([]);
AppMetrics
| where TimeGenerated > ago(range) and Name in ('sh.appointments.booked', 'sh.appointments.noshow')
| summarize booked = sumif(Sum, Name == 'sh.appointments.booked'), noshow = sumif(Sum, Name == 'sh.appointments.noshow') by department = tostring(Properties.department)
| extend noshow_rate = iff(booked == 0, 0.0, noshow / booked)
```

QRY-026 `stock-alerts` - stock-low log events; D3-P07. AppTraces.
```
let range = 7d;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and Message == 'stock.low'
| project TimeGenerated, resource_id = tostring(Properties.resource_id), event_id = tostring(Properties.event_id)
| order by TimeGenerated desc
```

QRY-027 `rag-latency-empty` - `rag.retrieve` latency and empty-result rate; D5-P07. AppDependencies.
```
let range = 24h;
let svc = dynamic([]);
AppDependencies
| where TimeGenerated > ago(range) and Name == 'rag.retrieve'
| summarize p95_ms = percentile(DurationMs, 95), calls = count(), empty = countif(toint(Properties.hits) == 0) by bin(TimeGenerated, 1h)
| extend empty_rate = todouble(empty) / calls
```

QRY-028 `llm-latency-429` - model latency and 429 rate at attempt level; D5-P06. AppDependencies, AppMetrics.
```
let range = 24h;
let svc = dynamic([]);
let calls = AppDependencies | where TimeGenerated > ago(range) and Name == 'llm.call' | summarize calls = count(), p95_ms = percentile(DurationMs, 95) by bin(TimeGenerated, 1h);
let errs = AppMetrics | where TimeGenerated > ago(range) and Name == 'sh.llm.errors' and tostring(Properties.code) == '429' | summarize e429 = sum(Sum) by bin(TimeGenerated, 1h);
calls | join kind=leftouter errs on TimeGenerated
| extend rate_429 = iff(calls == 0, 0.0, coalesce(e429, 0.0) / calls)
| project TimeGenerated, calls, p95_ms, rate_429
```

QRY-029 `agent-duration` - agent duration p50/p95 from `agent.run` spans (metric histograms have no percentiles); D5-P02. AppDependencies.
```
let range = 24h;
let svc = dynamic([]);
AppDependencies
| where TimeGenerated > ago(range) and Name == 'agent.run'
| summarize p50 = percentile(DurationMs, 50), p95 = percentile(DurationMs, 95), runs = count() by agent = tostring(Properties.agent), bin(TimeGenerated, 1h)
```

QRY-030 `gateway-401` - gateway 401/413/429 by client address (forged or expired tokens never reach services); D6-P01. AppRequests (APIM role).
```
let range = 24h;
let svc = dynamic([]);
AppRequests
| where TimeGenerated > ago(range) and AppRoleName == '__APIM_ROLE__' and ResultCode in ('401', '413', '429')
| summarize n = count() by ResultCode, client = ClientIP, bin(TimeGenerated, 5m)
```

QRY-040 `restricted-access-by-role` - audit reads/writes by role and resource type; D6-P03. AppTraces.
```
let range = 24h;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and tostring(Properties.audit) =~ 'true' and Message in ('audit.read', 'audit.write')
| summarize n = count() by user_role = tostring(Properties.user_role), resource_type = tostring(Properties.resource_type), action = tostring(Properties.action), bin(TimeGenerated, 1h)
```

QRY-041 `after-hours-access` - restricted access outside working hours (`after_hours` set by the audit writer, 4.3); D6-P04. AppTraces.
```
let range = 7d;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and tostring(Properties.audit) =~ 'true' and Message in ('audit.read', 'audit.write') and tostring(Properties.after_hours) =~ 'true'
| where tostring(Properties.user_role) in ('receptionist', 'billing_officer', 'administrator')
| summarize n = count() by user_role = tostring(Properties.user_role), resource_type = tostring(Properties.resource_type), AppRoleName, bin(TimeGenerated, 1h)
```

QRY-042 `unusual-access-volume` - hourly audit reads per role above 3x the 7-day hourly median (minimum base 5); D6-P05. AppTraces.
```
let range = 7d;
let svc = dynamic([]);
let hourly = AppTraces
| where TimeGenerated > ago(range) and tostring(Properties.audit) =~ 'true' and Message == 'audit.read'
| summarize n = count() by user_role = tostring(Properties.user_role), h = bin(TimeGenerated, 1h);
let base = hourly | summarize median_n = percentile(n, 50) by user_role;
hourly | lookup base on user_role
| where h > ago(24h) and n > 3 * max_of(median_n, 5)
| project h, user_role, n, median_n
```

QRY-043 `audit-volume` - audit-event volume per component; D6-P06. AppTraces.
```
let range = 24h;
let svc = dynamic([]);
AppTraces
| where TimeGenerated > ago(range) and tostring(Properties.audit) =~ 'true'
| summarize n = count() by AppRoleName, bin(TimeGenerated, 1h)
| render timechart
```

### 8.3 Generic metric query `M(name, agg, split)` (dashboard panels)

```
AppMetrics
| where TimeGenerated > ago(range) and Name == '<name>' and (array_length(svc) == 0 or AppRoleName in (svc))
| summarize sum_v = sum(Sum), n = sum(ItemCount), max_v = max(Max), last_v = arg_max(TimeGenerated, Sum / ItemCount) by bin(TimeGenerated, <Bin>), <split> = tostring(Properties.<split>)
```
`agg`: `sum` = `sum_v`; `avg` = `sum_v / n` (histograms); `max` = `max_v`; `last` = gauge value `last_v`.

## 9. Alert rules (spec 7.7)

### 9.1 Alert files and the 13 alerts

Spec 7.7 lists 12 alert rows; "Token or cost budget" has two conditions (daily tokens/cost; 80 and 100 percent of the monthly budget) and is split into two ids, giving 13. Ids follow the spec table order. File `monitoring/alerts/alr-NNN-<slug>.json`: `{id, name, title, kind, severity, window, frequency, runbook, description, rules:[{suffix, scope, query|metric, operator, threshold, aggregation, split_by}]}`; Azure rule name = `<id lower>-<name>[-<suffix>]` (e.g. `alr-003-booking-latency`); tag `project=smarthospital`; every rule uses the action group of 9.2; `kind` = `metric` | `scheduled_query` | `availability` | `budget`. Severity = Azure severity number (Sev 1 = 1). Failed request = HTTP 5xx.

| Id | Name | Signal | Exact condition | Window / frequency | Sev | Runbook anchor |
|---|---|---|---|---|---|---|
| ALR-001 | `service-down` | (a) availability (KQL on `AppAvailabilityResults`); (b) metric | (a) a test failed from >= 2 distinct locations; (b) Container Apps `Replicas` average < 1, one rule per app with min replicas 1 (suffix = app) | (a) 10 min / 5 min; (b) 5 min / 1 min | 1 | `#alr-001-service-down` |
| ALR-002 | `high-failure-rate` | log (KQL) | failed requests > 5 percent on any `AppRoleName` with >= 20 requests | 5 min / 1 min | 2 | `#alr-002-high-failure-rate` |
| ALR-003 | `booking-latency` | log (KQL) | p95 of `POST /v1/appointments` on `appointment-service` > 800 ms with >= 10 calls | 10 min / 5 min | 3 | `#alr-003-booking-latency` |
| ALR-004 | `dead-letter-messages` | (a) metric; (b) log (KQL) | (a) Service Bus `DeadletteredMessages` > 0 in 3 consecutive 5-min bins (= a dead letter older than 15 min); (b) `sh.events.dead_lettered` sum > 5 | (a) 15 min / 5 min; (b) 10 min / 5 min | 2 | `#alr-004-dead-letter-messages` |
| ALR-005 | `event-backlog` | log (KQL) on gauge X04 | `sh.events.oldest_age_s` > 120 s on any critical subscription (01 5.3): `emr-events/lab-service`, `emr-events/pharmacy-service`, `lab-events/emr-service`, `lab-events/notification-service` | 5 min / 1 min | 2 | `#alr-005-event-backlog` |
| ALR-006 | `critical-lab-alert-late` | log (KQL) | `sh.lab.critical_alerts{status=late}` sum > 0 (`late` is emitted when no ack after `CRITICAL_ACK_TARGET_MIN`, D20) | 5 min / 1 min | 1 | `#alr-006-critical-lab-alert-late` |
| ALR-007 | `container-instability` | metric | `RestartCount` total > 3 per app (25 rules, suffix = app) | 15 min / 5 min | 2 | `#alr-007-container-instability` |
| ALR-008 | `database-pressure` | metric | (a) PostgreSQL `cpu_percent` avg > 85; (b) `active_connections` avg > `__PG_CONN_THRESHOLD__` (80 percent of `max_connections`) | 10 min / 5 min | 3 | `#alr-008-database-pressure` |
| ALR-009 | `llm-throttling` | log (KQL) | 429 rate = `sh.llm.errors{429}` / `llm.call` spans > 0.10 with >= 20 calls | 10 min / 5 min | 3 | `#alr-009-llm-throttling` |
| ALR-010 | `guardrail-spike` | log (KQL) | blocks in the last hour > 3 x the hourly mean of the previous 7 days AND >= 5 blocks | 1 h / 15 min | 3 | `#alr-010-guardrail-spike` |
| ALR-011 | `suspicious-access` | log (KQL) | (a) > 10 `access.denied` per (`source_ip`, `user_role`); (b) > 10 gateway 401 per client IP; (c) any audit access with `after_hours=true` by role `receptionist`, `billing_officer` or `administrator` (05 1.4 item 6; clinical roles exempt) | (a),(b) 5 min / 1 min; (c) 30 min / 5 min | 2 | `#alr-011-suspicious-access` |
| ALR-012 | `token-budget` | log (KQL) | any agent's daily chat tokens > `DAILY_TOKEN_BUDGET`, or total estimated daily cost > `__DAILY_COST_BUDGET__` | 1 day / 1 h | 3 | `#alr-012-token-budget` |
| ALR-013 | `monthly-budget` | budget | Azure budget `AZ_BUDGET_AMOUNT`: notifications at 80 percent and 100 percent of actual cost to `AZ_BUDGET_EMAIL` | monthly | 3 | `#alr-013-monthly-budget` |

Notes: (1) ALR-001(b) covers the 12 apps with min replicas 1 (01 6.1: appointment, identity, patient, doctor-staff, bed-ward, emr, lab, pharmacy, billing, notification, orchestrator, concierge-agent); `scripts/scale_all.sh 0` disables these rules (`az monitor metrics alert update --enabled false`), `scale_all.sh 1` re-enables them. (2) ALR-001(a) needs both availability tests (9.3). (3) Queries stored in the alert files (threshold column named in comment):

```
// ALR-001(a)  threshold: locations >= 2
AppAvailabilityResults | where TimeGenerated > ago(10m) and Success == false
| summarize locations = dcount(Location) by Name

// ALR-002  threshold: failure_rate > 0.05, split AppRoleName
AppRequests | where TimeGenerated > ago(5m)
| summarize total = count(), failed = countif(Success == false) by AppRoleName
| where total >= 20 | extend failure_rate = todouble(failed) / total

// ALR-003  threshold: p95_ms > 800
AppRequests | where TimeGenerated > ago(10m) and AppRoleName == 'appointment-service' and Name == 'POST /v1/appointments'
| summarize p95_ms = percentile(DurationMs, 95), calls = count() | where calls >= 10

// ALR-004(b)  threshold: dead > 5
AppMetrics | where TimeGenerated > ago(10m) and Name == 'sh.events.dead_lettered' | summarize dead = sum(Sum)

// ALR-005  threshold: age_s > 120, split sub
AppMetrics | where TimeGenerated > ago(5m) and Name == 'sh.events.oldest_age_s'
| extend sub = strcat(tostring(Properties.topic), '/', tostring(Properties.subscription))
| where sub in ('emr-events/lab-service', 'emr-events/pharmacy-service', 'lab-events/emr-service', 'lab-events/notification-service')
| summarize age_s = max(Sum / ItemCount) by sub

// ALR-006  threshold: late > 0
AppMetrics | where TimeGenerated > ago(5m) and Name == 'sh.lab.critical_alerts' and tostring(Properties.status) == 'late'
| summarize late = sum(Sum)

// ALR-009  threshold: rate_429 > 0.10
let e = toscalar(AppMetrics | where TimeGenerated > ago(10m) and Name == 'sh.llm.errors' and tostring(Properties.code) == '429' | summarize sum(Sum));
AppDependencies | where TimeGenerated > ago(10m) and Name == 'llm.call'
| summarize calls = count() | where calls >= 20 | extend rate_429 = coalesce(e, 0.0) / calls

// ALR-010  threshold: blocks > 3 * baseline_h and blocks >= 5
let cur = toscalar(AppMetrics | where TimeGenerated > ago(1h) and Name == 'sh.agent.guardrail_blocks' | summarize sum(Sum));
let base = toscalar(AppMetrics | where TimeGenerated between (ago(7d) .. ago(1h)) and Name == 'sh.agent.guardrail_blocks' | summarize sum(Sum) / 167.0);
print blocks = coalesce(cur, 0.0), baseline_h = coalesce(base, 0.0)

// ALR-011(a)  threshold: n > 10, split who
AppTraces | where TimeGenerated > ago(5m) and Message == 'access.denied'
| summarize n = count() by who = strcat(tostring(Properties.source_ip), '/', tostring(Properties.user_role))
// ALR-011(b)  threshold: n > 10, split ClientIP
AppRequests | where TimeGenerated > ago(5m) and AppRoleName == '__APIM_ROLE__' and ResultCode == '401' | summarize n = count() by ClientIP
// ALR-011(c)  threshold: n > 0
AppTraces | where TimeGenerated > ago(30m) and tostring(Properties.audit) =~ 'true' and tostring(Properties.after_hours) =~ 'true' and tostring(Properties.user_role) in ('receptionist', 'billing_officer', 'administrator')
| summarize n = count() by role = tostring(Properties.user_role)

// ALR-012  threshold: any row
let price = datatable(kind: string, per1k: real) ['prompt', __PRICE_PROMPT_PER_1K__, 'completion', __PRICE_COMPLETION_PER_1K__, 'embedding', __PRICE_EMBED_PER_1K__];
AppMetrics | where TimeGenerated > startofday(now()) and Name == 'sh.llm.tokens'
| extend agent = tostring(Properties.agent), kind = tostring(Properties.kind)
| summarize tokens = sum(Sum) by agent, kind | lookup price on kind
| extend cost = tokens / 1000.0 * per1k
| summarize chat_tokens = sumif(tokens, kind != 'embedding'), cost = sum(cost) by agent
| summarize over = countif(chat_tokens > __DAILY_TOKEN_BUDGET__), total_cost = sum(cost)
| where over > 0 or total_cost > __DAILY_COST_BUDGET__
```

### 9.2 Action group (`monitoring/action_group.json`)

Name `AZ_ACTION_GROUP_NAME`, short name `shalerts`. Receivers: e-mail `oncall` = `ALERT_EMAIL`; webhook `teams` = `TEAMS_WEBHOOK_URL` (common alert schema; skipped when empty, H6). All rules and the budget use it; metric and log alerts auto-resolve. `apply.py` prints the group name only.

### 9.3 Availability tests (`monitoring/availability.json`, spec Phase 11 step 6)

| Test (web test name) | Request | Success | Frequency | Locations |
|---|---|---|---|---|
| `avail-gateway` | `GET __GATEWAY_URL__/identity/.well-known/openid-configuration` (gateway-level health; `/health` is not routed, 01 6.4) | 200 and body contains `jwks_uri` | 5 min | the two App Insights location ids in `AVAIL_LOCATIONS` (default `us-va-ash-azr,emea-nl-ams-azr`) |
| `avail-search-slots` | synthetic transaction: `GET __GATEWAY_URL__/appointment/v1/appointments/slots?department_id=<first seeded department>&from=<today+1>&to=<today+8>` (02 ap1), header `Authorization: Bearer <probe token>` | 200 and body contains `items` | 5 min | same two |

Probe token: login of the seeded user `synthetic-monitor` (02: role `patient`, unbound) with the optional login field `ttl_days` (honoured ONLY for that username, max `PROBE_TOKEN_TTL_DAYS`, default 7; 02 addition). `apply_monitoring.sh avail` logs in, re-issues the token, and rewrites the test header and the `from`/`to` dates, so it must be re-run at least weekly (deploy.sh all does it). An expired token or stale dates turn the test red: the ALR-001 runbook lists "probe token expired" as first check. Results land in `AppAvailabilityResults` (`Name` = test name).

## 10. SLOs (spec 7.8)

Spec 7.8 has 8 rows; SLO-009 is added (own, justified: the critical-lab acknowledgement target of D20 has an alert but no SLO). Ids = table order. Definition files: `monitoring/slo.json` = array of `{id, name, sli_good, sli_valid, target, window, query, tile_on}`; query file = `QRY-0nn` with `nn` = 30 + SLO number (`QRY-031..QRY-039`, file `QRY-03n-slo-<slug>.kql`). Each query returns `good`, `valid`, `sli = good/valid`. Error-budget note: budget = `valid * (1 - target)`; the tile shows `budget_left = 1 - (valid - good) / (valid * (1 - target))`, red when below 0, amber below 0.25; no burn-rate alerts (kept simple, spec 7.7 alerts cover fast failures).

| Id | SLI (spec wording) | Good events / valid events | Target | Window | Query (slug) | Tile on |
|---|---|---|---|---|---|---|
| SLO-001 | Gateway availability (successful health checks) | `AppAvailabilityResults` with `Success` for test `avail-gateway` / all results of that test | 99.5 percent | 30 days | QRY-031 `gateway-availability` | D1 |
| SLO-002 | Booking API requests faster than 800 ms | `POST /v1/appointments` requests with `DurationMs < 800` / all such requests | 95 percent | 30 days | QRY-032 `booking-fast` | D1 |
| SLO-003 | Booking requests succeeding (non-5xx) | same requests with `toint(ResultCode) < 500` / all | 99 percent | 30 days | QRY-033 `booking-success` | D1 |
| SLO-004 | Lab results delivered to EMR within 60 seconds of entry | `lab.result.entered` events with a matching `lab_result.copied` (same `result_id`) <= 60 s later / `lab.result.entered` events | 95 percent | 7 days | QRY-034 `lab-to-emr` | D1, D4 |
| SLO-005 | Critical lab alerts delivered to a doctor within 1 minute | `critical_alert.detected` with `notification.delivered` (same `alert_id`) <= 60 s later / `critical_alert.detected` | 99 percent | 7 days | QRY-035 `critical-delivery` | D1, D4 |
| SLO-006 | Events processed without dead-lettering | `sh.events.consumed` sum / (`consumed` + `dead_lettered`) sum | 99.9 percent | 7 days | QRY-036 `events-processed` | D1, D4 |
| SLO-007 | Agent requests completed without system error | `sh.agent.runs` with status `ok` or `blocked` / all runs (a guardrail block is not a system error) | 97 percent | 7 days | QRY-037 `agent-success` | D1 |
| SLO-008 | Time to detect a simulated incident (drill) | manual: `detect_minutes` of each drill report (`docs/drills/DRL-00n.json`) <= 5 | 5 minutes or less | per drill | QRY-038 (static datatable generated by `scripts/drill/*` into `monitoring/slo_drills.json`; tile shows the worst of the latest drills) | D1 |
| SLO-009 | Critical lab alerts acknowledged within `CRITICAL_ACK_TARGET_MIN` | `critical_alert.acknowledged` with ack <= `__CRITICAL_ACK_TARGET_MIN__` min after detection / `critical_alert.detected` | 95 percent | 7 days | QRY-039 `critical-ack` | D1 |

```
// QRY-031 (SLO-001)
let range = 30d;
let svc = dynamic([]);
AppAvailabilityResults | where TimeGenerated > ago(range) and Name == 'avail-gateway'
| summarize good = countif(Success == true), valid = count() | extend sli = todouble(good) / valid

// QRY-032 (SLO-002)
let range = 30d;
let svc = dynamic([]);
AppRequests | where TimeGenerated > ago(range) and AppRoleName == 'appointment-service' and Name == 'POST /v1/appointments'
| summarize good = countif(DurationMs < 800), valid = count() | extend sli = todouble(good) / valid

// QRY-033 (SLO-003)
let range = 30d;
let svc = dynamic([]);
AppRequests | where TimeGenerated > ago(range) and AppRoleName == 'appointment-service' and Name == 'POST /v1/appointments'
| summarize good = countif(toint(ResultCode) < 500), valid = count() | extend sli = todouble(good) / valid

// QRY-034 (SLO-004)
let range = 7d;
let svc = dynamic([]);
AppTraces | where TimeGenerated > ago(range) and Message in ('lab.result.entered', 'lab_result.copied')
| extend rid = tostring(Properties.result_id)
| summarize entered = min(iff(Message == 'lab.result.entered', TimeGenerated, datetime(null))), copied = min(iff(Message == 'lab_result.copied', TimeGenerated, datetime(null))) by rid
| where isnotnull(entered)
| summarize good = countif(isnotnull(copied) and datetime_diff('second', copied, entered) <= 60), valid = count() | extend sli = todouble(good) / valid

// QRY-035 (SLO-005)
let range = 7d;
let svc = dynamic([]);
AppTraces | where TimeGenerated > ago(range) and Message in ('critical_alert.detected', 'notification.delivered') and isnotempty(tostring(Properties.alert_id))
| extend alert = tostring(Properties.alert_id)
| summarize det = min(iff(Message == 'critical_alert.detected', TimeGenerated, datetime(null))), dlv = min(iff(Message == 'notification.delivered', TimeGenerated, datetime(null))) by alert
| where isnotnull(det)
| summarize good = countif(isnotnull(dlv) and datetime_diff('second', dlv, det) <= 60), valid = count() | extend sli = todouble(good) / valid

// QRY-036 (SLO-006)
let range = 7d;
let svc = dynamic([]);
AppMetrics | where TimeGenerated > ago(range) and Name in ('sh.events.consumed', 'sh.events.dead_lettered')
| summarize good = sumif(Sum, Name == 'sh.events.consumed'), dead = sumif(Sum, Name == 'sh.events.dead_lettered')
| extend valid = good + dead, sli = iff(good + dead == 0, 1.0, good / (good + dead))

// QRY-037 (SLO-007)
let range = 7d;
let svc = dynamic([]);
AppMetrics | where TimeGenerated > ago(range) and Name == 'sh.agent.runs'
| summarize good = sumif(Sum, tostring(Properties.status) in ('ok', 'blocked')), valid = sum(Sum) | extend sli = iff(valid == 0, 1.0, good / valid)

// QRY-039 (SLO-009)
let range = 7d;
let svc = dynamic([]);
AppTraces | where TimeGenerated > ago(range) and Message in ('critical_alert.detected', 'critical_alert.acknowledged')
| extend alert = tostring(Properties.alert_id)
| summarize det = min(iff(Message == 'critical_alert.detected', TimeGenerated, datetime(null))), ack = min(iff(Message == 'critical_alert.acknowledged', TimeGenerated, datetime(null))) by alert
| where isnotnull(det)
| summarize good = countif(isnotnull(ack) and datetime_diff('minute', ack, det) <= __CRITICAL_ACK_TARGET_MIN__), valid = count() | extend sli = todouble(good) / valid
```

QRY-038 (SLO-008): `datatable(drill: string, detect_minutes: real, at: datetime)` generated from `monitoring/slo_drills.json`; `sli = max(detect_minutes)`, status green when <= 5.

## 11. Runbook and drills (spec 7.11)

### 11.1 Runbook skeleton (`monitoring/runbook.md`)

File structure: intro (how to use, where dashboards are, how to find a trace by correlation id with QRY-003), then one section per alert, heading exactly `## ALR-NNN <name>`, containing four bold labels in this order: `Meaning`, `Confirm`, `Mitigate`, `Escalate`, plus `Related` (dashboard panels, queries, error codes from 5.2). Required content (spec 7.11 rows mapped to the 13 alerts):

| Alert | Meaning | Confirm | Mitigate | Escalate to |
|---|---|---|---|---|
| ALR-001 | a component or the gateway is unreachable | availability result locations (QRY-031); `PM(Replicas)`; if only `avail-search-slots` fails check the probe token expiry first (re-run `apply_monitoring.sh avail`); recent deployment (QRY-020)? | roll back to the previous revision (`scripts/rollback.sh <key>`), restart revision, scale up | service owner |
| ALR-002 | > 5 percent 5xx on a service | failures view + application map: which service, which `error_code` (QRY-021), recent deployment? | roll back, restart, scale up; check dependency (QRY-023) | service owner |
| ALR-003 | booking p95 > 800 ms | QRY-010 for `POST /v1/appointments`; slow `db.query` spans (QRY-022); PostgreSQL CPU/connections (D2-P03) | remove the cause (long query, lock), scale the app, restore DB capacity; compare dashboards before/after | service owner |
| ALR-004 | dead-lettered events | which subscription (QRY-006), the `failed_work` list (`GET /v1/admin/failed-work`, QRY-014), error code in the log (`event.dead_lettered`); one bad message or a broken consumer? | fix the consumer or data; `redrive` valid items; `discard` malformed with reason; `tools/dlq_replay.py` to list/purge the DLQ | platform owner |
| ALR-005 | critical subscription backlog (oldest message > 2 min) | QRY-019 + consumer replicas + KEDA scale; slow database? | scale consumers, fix slow query, pause producers temporarily if needed | platform owner |
| ALR-006 | a critical lab value was not acknowledged within the target | trace the alert from lab-service to notification and agent (QRY-003 with the alert's correlation id; `critical_alert.*`, `notification.*` events) | re-send manually (`POST /v1/notifications` with key `critical-<alert_id>`), call the doctor, fix the failing hop | clinical lead and service owner |
| ALR-007 | more than 3 restarts in 15 min | `ContainerAppSystemLogs_CL` for the app (reason, exit code), CONFIG_ERROR logs (`config.invalid`), OOM (memory chart) | fix config/secret, roll back, raise memory limit | service owner |
| ALR-008 | database CPU or connection pressure | D2-P03; slow queries; connection count per service; load test running? | reduce parallelism, kill the offending session, raise the PostgreSQL SKU, lower app max replicas | platform owner |
| ALR-009 | Azure OpenAI throttling (429 rate > 10 percent) | `sh.llm.errors` by deployment (QRY-028), quota in Azure OpenAI | reduce parallelism, raise capacity (`CHAT_CAPACITY`), fall back to the rule-based flow for booking (concierge degrades to a friendly error and the REST booking path stays) | platform owner |
| ALR-010 | guardrail blocks above 3x baseline | `M(sh.agent.guardrail_blocks,sum,rule)` by rule; recent prompt/model/deployment change? | roll back the prompt/revision; if attack pattern, treat as ALR-011 | AI lead |
| ALR-011 | forbidden-access burst, forged tokens or after-hours access | who, which role, which records, when (QRY-005, QRY-030, QRY-040, QRY-041; audit rows via `GET /v1/audit`) | disable the account or token (identity user disable), rotate `gateway-shared-key` if leaked, review the audit log | security contact |
| ALR-012 | daily token or cost budget exceeded | QRY-016 per agent; unusual loop or load test? | lower `MAX_TOKENS_PER_REQUEST` / `DAILY_TOKEN_BUDGET`, stop the runaway job; the orchestrator already blocks with rule `token_budget` | AI lead |
| ALR-013 | monthly budget at 80 or 100 percent | cost analysis by resource | `scripts/scale_all.sh 0`, `infra/teardown.sh --pause`, delete test data | platform owner |

### 11.2 Fault-injection drills (spec 7.11, run on the deployed system)

Scripts `scripts/drill/drill_N.sh inject|restore` (01 layout); each prints UTC timestamps `INJECT_AT`, and `restore` prints `RESTORE_AT`. Azure CLI names come from `.env` (`AZ_RESOURCE_GROUP`, `AZ_APP_PREFIX`). Records go to `docs/drills/DRL-00N.json` (+ `.md` from the template), which feed SLO-008.

| # | Id | Fault to inject (command) | Expected signal | Alerts | Recovery (restore) | Record |
|---|---|---|---|---|---|---|
| 1 | DRL-001 | stop lab-service: `az containerapp revision deactivate -n <app>lab-service -g $RG --revision <active>` | `emr-events/lab-service` backlog grows (D4-P02), oldest age > 120 s, dead letters if delivery fails, lab turnaround rises, EMR calls to lab fail (`DEP_UNAVAILABLE`, `circuit.open`) | ALR-001(a)/(b), ALR-005, ALR-002 maybe | `az containerapp revision activate ...`; confirm backlog drains and event counts match (QRY-018): no lost events | detect, diagnose, recover minutes; screenshots of alert, D4, trace |
| 2 | DRL-002 | slow appointment DB: `psql` as admin on database `appointment`: `CREATE FUNCTION sh_slow() RETURNS trigger AS $$ BEGIN PERFORM pg_sleep(1.0); RETURN NEW; END $$ LANGUAGE plpgsql; CREATE TRIGGER sh_slow BEFORE INSERT ON appointments FOR EACH ROW EXECUTE FUNCTION sh_slow();` then run a booking load (`tests/load` 2 min) | booking p95 > 800 ms, slow `db.query` spans in traces, DB pressure | ALR-003, ALR-008 maybe | `DROP TRIGGER sh_slow ON appointments; DROP FUNCTION sh_slow();` compare dashboards before/after | same |
| 3 | DRL-003 | wrong model name on the concierge: `az containerapp update -n <app>concierge-agent -g $RG --set-env-vars CHAT_DEPLOYMENT=wrong-deployment` (Azure runs `AGENT_MODE=a2a`) | `sh.llm.errors`, `sh.agent.runs{failed}`, exception spike, chat returns the friendly error (`LLM_*`) | ALR-002 (agent errors), ALR-009 maybe | `az containerapp update ... --set-env-vars CHAT_DEPLOYMENT=<value from .env>` (new revision); chat works | same |
| 4 | DRL-004 | `python scripts/drill/forge_tokens.py --count 20 --gateway $GATEWAY_URL`: 10 forged/expired tokens (gateway 401) + 10 requests with a valid patient token to other patients' records (service 403) | gateway 401 burst (QRY-030), `sh.auth.failures`, `access.denied` events, audit rows | ALR-011(a)/(b) | block the source (APIM `ip-filter` named value or disable the user), confirm no data returned (all responses 401/403) | same |
| 5 | DRL-005 | `python scripts/drill/publish_malformed.py --topic lab-events` (publishes a body that violates the schema, `event_type` `LabResultReady`) | consumer errors `EVENT_SCHEMA_INVALID`, message dead-lettered at once (T5), `failed_work` rows, `sh.events.dead_lettered` | ALR-004 | `discard` the `failed_work` rows with reason, purge the DLQ (`tools/dlq_replay.py purge`), publish a valid event and confirm normal flow | same |

Post-incident review `DRL-006`: one scenario (default DRL-001), template 11.4.

### 11.3 Drill report template (`monitoring/drills/drill_report_template.md`)

Headings: `# Drill <id> - <title>`; `## Setup` (environment, revision, load); `## Injection` (command, `INJECT_AT`); `## Timeline` (table: event, UTC time, source); `## Times` (table: `detected_at` = first alert fired, `detect_minutes`, `diagnosed_at`, `diagnose_minutes`, `recovered_at`, `recover_minutes`); `## Signals seen` (alerts, dashboard panels, trace id, queries); `## Evidence` (screenshot filenames under `docs/screenshots/`); `## Outcome` (what worked, what did not); `## Follow-ups`.

### 11.4 Post-incident review template (`monitoring/drills/post_incident_review_template.md`)

Headings: `# Post-incident review - <id>`; `## Summary`; `## Impact` (who, how long, SLO budget consumed); `## Timeline`; `## Root cause`; `## What monitoring caught`; `## What monitoring missed`; `## What went well / badly`; `## Improvements` (table: action, owner, due, alert/dashboard/runbook change).

## 12. Privacy, retention, roles, cost (spec 7.12, 6.3, 7.9)

### 12.1 Privacy and retention

| Rule | Implementation |
|---|---|
| no names, phones, addresses, insurance ids, free text, lab values, prompts/responses in logs, traces or metric dimensions | section 4.5 (logger whitelist, scrub, span processor, tests) |
| keyed hash | `patient_ref` (D39) in logs, span attributes, audit rows, events; never in metric dimensions |
| separate audit store | authoritative: `audit_log` tables (append-only, administrator read, kept per design note); log lines with `audit=true` are the dashboard feed and are retained like telemetry |
| operational retention | Log Analytics and App Insights 30 days (01 5.1); no export |
| low cardinality | section 2.1 |
| prompt/response content | never logged; token counts only; evaluation transcripts go to the repo `evaluation/` outputs, not telemetry |

### 12.2 Roles and access

| Who | Access |
|---|---|
| SRE, engineers | Monitoring Reader on the resource group (01 5.2); no Key Vault, DB or audit-table access |
| security, compliance | Workbook Reader on workbook 06 (`AUDIT_READER_OBJECT_ID`, optional env read by `apply.py`; skipped if empty) + Log Analytics Reader |
| administrator (app role) | `GET /v1/audit`, `failed-work` endpoints |
| limitation to record in the design note | Monitoring Reader at resource-group scope can open every workbook in the group, including 06; strict separation requires assigning Monitoring Reader on individual resources instead of the group (documented option, not built) |

### 12.3 Cost controls

| Control | Value |
|---|---|
| Azure budget | `AZ_BUDGET_AMOUNT`, notifications 80 and 100 percent (ALR-013) |
| per-request token limit | `MAX_TOKENS_PER_REQUEST` (D44) |
| daily token budget per agent | `DAILY_TOKEN_BUDGET`; block rule `token_budget`; alert ALR-012; dashboard D5-P05 |
| log ingestion | Log Analytics daily cap `AZ_LAW_DAILY_CAP_GB`; trace sampling `OTEL_TRACES_SAMPLER_ARG`; `LOG_SAMPLE_HTTP` (default 0.1 in Azure) samples 2xx `http.request` lines only; weekly review of the `Usage` table (`Usage | summarize GB = sum(Quantity)/1000 by DataType`) |
| Container Apps logs | environment created with `--logs-destination log-analytics` on `AZ_LAW_NAME`: console logs -> `ContainerAppConsoleLogs_CL`, system logs -> `ContainerAppSystemLogs_CL` (spec Phase 11 step 5); JSON stdout lines are the fallback copy of `AppTraces` |

## 13. Instrumentation contract (`common/`)

Public API; services and agents call only these names. Signatures are Python type hints; all are importable at module level.

### 13.1 `common.telemetry`

```
def setup_telemetry(service_name: str) -> None            # idempotent; no-op if ENV_NAME == 'test' or no connection string
def get_tracer() -> opentelemetry.trace.Tracer             # name 'smarthospital'
def start_span(name: str, attributes: dict[str, Any] | None = None, kind: SpanKind = SpanKind.INTERNAL,
               start_time: int | None = None, parent_traceparent: str | None = None) -> ContextManager[Span]
def traced(name: str, attrs: Callable[..., dict] | None = None) -> Callable   # decorator form of start_span (sync + async)
def inject_headers(headers: dict[str, str]) -> dict[str, str]   # adds traceparent and X-Correlation-Id
def current_traceparent() -> str | None
def current_trace_id() -> str                              # 32 hex or 32 zeros
def continue_trace(traceparent: str | None) -> ContextManager[None]   # attach remote context
def set_span_attrs(**attrs: Any) -> None                   # on the active span; forbidden keys dropped
def record_error(exc: BaseException, code: str | None = None) -> None   # 5.3
def shutdown_telemetry() -> None
FORBIDDEN_KEYS: frozenset[str]                             # shared with common.logging
class PrivacySpanProcessor(SpanProcessor)                  # drops forbidden attribute keys, masks url path segments with digits, db.statement -> first keyword
```
`setup_telemetry` calls `configure_azure_monitor(connection_string=..., sampling_ratio from OTEL_TRACES_SAMPLER_ARG)`, sets `OTEL_SERVICE_NAME` default, resource attributes `service.name`, `service.namespace=smarthospital`, `deployment.environment=ENV_NAME`, adds `PrivacySpanProcessor`, instruments FastAPI, httpx, SQLAlchemy/psycopg, Service Bus (azure-core tracing). Exporter in tests: in-memory (`common.fakes.telemetry.InMemorySpanExporter`, `InMemoryMetricReader`).

### 13.2 `common.logging`

```
def setup_logging(service_name: str, level: str | None = None) -> None   # JSON formatter on stdout + OTel logging handler; level from LOG_LEVEL
def get_logger(name: str | None = None) -> SHLogger
class SHLogger:  # event first, fields as kwargs
    def debug(self, event: str, **fields: Any) -> None
    def info(self, event: str, **fields: Any) -> None
    def warning(self, event: str, **fields: Any) -> None
    def error(self, event: str, **fields: Any) -> None       # accepts exc: BaseException | None via field `exc`
    def critical(self, event: str, **fields: Any) -> None
    def audit(self, event: str, **fields: Any) -> None       # level INFO, sets audit=true, adds after_hours
correlation_id_var: ContextVar[str | None]; patient_ref_var: ContextVar[str | None]; user_role_var: ContextVar[str | None]
def new_correlation_id() -> str                              # 'c-' + 12 hex
def set_correlation_id(value: str | None) -> Token           # validates ^[A-Za-z0-9_-]{1,64}$ else generates
def get_correlation_id() -> str
def bind(**fields: Any) -> ContextManager[None]              # temporary context fields (patient_ref, user_role, operation)
def scrub(text: str) -> str                                  # redacts phones, e-mails, bearer tokens
ALLOWED_FIELDS: frozenset[str]; FORBIDDEN_KEYS: frozenset[str]
# FORBIDDEN_KEYS (lower-case match, also as suffix after '_'): name, first_name, last_name, full_name, phone, mobile, email, address, insurance_id, policy_no, note, notes, text, message_text, prompt, response, content, value, result_value, dob, password, secret, token, authorization, patient_id
```

### 13.3 `common.metrics`

```
@dataclass(frozen=True) class MetricSpec: name: str; kind: Literal['counter','histogram','gauge']; unit: str; dims: dict[str, frozenset[str] | None]
METRICS: dict[str, MetricSpec]                               # every row of 2.3 (M01-M21, X01-X07) keyed by name
DIM_VALUES: dict[str, frozenset[str]]                        # the sets of 2.2 by dimension key
def add(name: str, value: float = 1, **dims: str) -> None    # counters
def observe(name: str, value: float, **dims: str) -> None    # histograms
def register_gauge(name: str, callback: Callable[[], Iterable[tuple[float, dict[str, str]]]]) -> None   # observable gauges
def channel_for(appointment_channel: str) -> str             # 'patient'->'portal', 'reception'->'reception', 'agent'->'agent' (M01)
```
Rejection rule of 2.1 is implemented inside `add`/`observe`/`register_gauge`. Helper constants: `M_APPOINTMENTS_BOOKED = 'sh.appointments.booked'` etc., one per metric (so call sites never type a name).

### 13.4 `common.errors`

```
class SHError(Exception): code: str; http_status: int; retryable: bool; alert: str; message: str; detail: dict
# subclasses of 5.1 (ValidationError, NotFoundError, ConflictError, IdempotencyKeyReusedError, AuthInvalidError, AuthForbiddenError,
#   DependencyTimeoutError, DependencyUnavailableError, DatabaseError, EventPublishError, EventDeadLetterError, EventSchemaError,
#   LLMRateLimitError, LLMTimeoutError, LLMFilteredError, GuardrailBlockedError, ApprovalExpiredError, ConfigError, InternalError)
@dataclass(frozen=True) class ErrorSpec: code: str; http_status: int; retryable: bool; alert: str; cls: type[SHError]
ERROR_CODES: dict[str, ErrorSpec]                            # the table of 5.2
def from_exception(exc: BaseException) -> SHError            # mapping rules of 5.3
def error_body(err: SHError, correlation_id: str) -> dict    # {"error": {"code", "message", "correlation_id"}}
def register_exception_handlers(app: FastAPI) -> None
def raise_for_status_error(status: int, code_hint: str | None = None) -> NoReturn   # used by ServiceClient
```

### 13.5 `common.middleware`

```
def install_middleware(app: FastAPI, service_name: str, health_checks: dict[str, Callable[[], Awaitable[bool]]] | None = None) -> None
#   order (outermost first): CorrelationMiddleware -> GatewayKeyMiddleware -> RequestLogMiddleware; then register_exception_handlers; then add_health_routes
class CorrelationMiddleware      # 3.3: sets correlation_id_var, echoes X-Correlation-Id, sets span attrs correlation_id/user_role/patient_ref when known
class GatewayKeyMiddleware       # D34: 401 AUTH_INVALID + sh.auth.failures{reason=gateway_key} when ENFORCE_GATEWAY_KEY and header missing/wrong; exempt /health /ready /.well-known/*
class RequestLogMiddleware       # one http.request line per request (levels and sampling of 4.2), duration_ms, status, operation = '<METHOD> <route template>'
def add_health_routes(app: FastAPI, service_name: str, checks: dict[str, Callable[[], Awaitable[bool]]]) -> None   # 6
def operation_name(request: Request) -> str                  # '<METHOD> <route template>'
```
Related names owned by other `common` modules but used here: `common.privacy.patient_ref(patient_id) -> str`, `common.audit.record(...)` (calls `get_logger().audit(...)`, `metrics.add('sh.auth.failures', ...)` on deny), `common.clock.now()`.

### 13.6 Where each service calls them

`main.py` of every component: `setup_logging(SERVICE_NAME)`; `setup_telemetry(SERVICE_NAME)`; `app = FastAPI(...)`; `install_middleware(app, SERVICE_NAME, checks)`. Business code calls only `get_logger()`, `metrics.add/observe`, `start_span`, and raises typed errors. Consumer base and outbox relay own `event.*` spans and `sh.events.*`/`sh.outbox.*` metrics (services do not emit them). BaseAgent owns `agent.*`/`llm.*`/`tool.*`/`guardrail.*`/`rag.*` spans and `sh.agent.*`/`sh.llm.*` (agents do not emit them).

## 14. Names defined here

| Kind | Names |
|---|---|
| Metric ids and names | M01-M21 (spec) and X01-X07: `sh.outbox.pending`, `sh.outbox.oldest_age_s`, `sh.events.duplicates`, `sh.events.oldest_age_s`, `sh.failed_work.open`, `sh.agent.approvals_pending`, `sh.lab.critical_ack_ms` |
| Dimension value sets | 2.2 where 05/02 do not fix them: guardrail rules, llm error codes, agent keys + `orchestrator` + `system`, kind sets |
| Log events | all names of 4.2 |
| Log fields | extras list of 4.1 (`after_hours`, `actor_role`, `source_ip`, `result_id`, ...) |
| Error codes | `EVENT_SCHEMA_INVALID`, `LLM_FILTERED`, `IDEMPOTENCY_KEY_REUSED` (also in 01), `INTERNAL_ERROR`, `DB_CONFLICT` as the single 409 conflict code; typed exceptions of 5.1 |
| Ids | alerts ALR-001..013; SLOs SLO-001..009; queries QRY-001..006, 010..030, 031..039, 040..043; panels `D<n>-P<nn>`; drills DRL-001..006; web tests `avail-gateway`, `avail-search-slots`; query pack `sh-query-pack`; diagnostic setting `sh-to-law` |
| Files | `monitoring/apply.py`, `monitoring/availability.json`, `monitoring/slo_drills.json`, `monitoring/drills/*.md`, `scripts/drill/forge_tokens.py`, `scripts/drill/publish_malformed.py` |
| Env vars (new) | `LOG_SAMPLE_HTTP` (default `1.0` local, `0.1` Azure), `AVAIL_LOCATIONS`, `PROBE_TOKEN_TTL_DAYS` (7), `AUDIT_READER_OBJECT_ID` (optional), `TOKEN_PRICE_PROMPT_PER_1K`, `TOKEN_PRICE_COMPLETION_PER_1K`, `TOKEN_PRICE_EMBED_PER_1K` (monitoring estimates, set by the human; example numbers only), `DAILY_COST_BUDGET` |
| Substitution tokens | the `__TOKEN__` list of 1.3 |
| `common` modules/functions | section 13 |

## 15. Additions needed in other files

| In file | Addition |
|---|---|
| 01 | env vars of section 14; section 7 SLO count: spec 7.8 has 8 rows, SLO-009 added here; alert count 13 (spec row split); `common/health` lives in `common/middleware.py`; `monitoring/apply.py`, `availability.json`, `slo_drills.json` in the layout; `scripts/scale_all.sh` toggles the ALR-001(b) rules; `AGENT_MODE=a2a` is the Azure setting (drill 3) |
| 02 | `POST /v1/auth/login` accepts optional `ttl_days` (1..`PROBE_TOKEN_TTL_DAYS`) only for username `synthetic-monitor`; new codes `EVENT_SCHEMA_INVALID` and `LLM_FILTERED` (not returned over HTTP / chat 200 body); saga correlation override (3.3) applies in `POST /v1/admissions` and its lifecycle endpoints; the `/ready` body of 02 0.x equals section 6 |
| 03 | relay copies the outbox row `traceparent` and `correlation_id` into the envelope unchanged; consumer-published events copy `correlation_id` from the consumed envelope (3.2) |
| 04 | outbox columns `traceparent`, `correlation_id`; `approval_tasks.traceparent`, `approval_tasks.correlation_id`; `audit_log` already has `correlation_id`, `trace_id`; `failed_work` as 5.4 |
| 05 | log events `access.denied` / `audit.*` use field names `user_role`, `operation`, `reason`, `after_hours` (05 1.4 item 4 mentions `role`/`route`: read as `user_role`/`operation`); ward code = `ward_type` for the `ward` dimension |
| 06 | guardrail rule names of 2.2 are the exact `rule` values; agent keys of 2.2; each agent emits only through `BaseAgent` (13.6); `rag.empty` and `llm.failed` log events |
