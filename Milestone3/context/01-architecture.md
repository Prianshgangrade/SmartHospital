# 01 - Architecture

Ground truth for components, ports, call graph, decisions, env vars, Azure resources, topology, build order and repo layout of the Smart Hospital Platform (CityCare, fictional; synthetic data only; training exercise, agents give decision support only). Source: `docs/spec/milestone3-spec.txt` (capstone guide) plus the resolved decisions in section 3. Authority when context files disagree: 01 > 05 > 02 > 03 > 04 > 06 > 07 for structure and names; the spec for requirements. Never put real endpoints, regions, resource names, deployment names or secrets in code or context: refer to env var names (section 4).

Naming conventions used everywhere:
- Component key = lowercase snake_case (`bed_ward`); component name = kebab-case (`bed-ward-service`); both are fixed by the table in section 1.
- `SERVICE_NAME` env value = component name. Event envelope `producer` = component name (spec example `appointment-service`).
- Services expose `/v1/...` REST, `/health`, `/ready`, `/docs`, `/openapi.json`. Every container listens on 8000 in Azure; locally on the port of section 1.
- All timestamps are UTC ISO-8601 with `Z`. Ids are opaque strings; formats are fixed in 04.

## 1. Components

`Container App` = `${AZ_APP_PREFIX}` + name (prefix may be empty; max 32 chars). `DB / role` = database name and its only login role on the single PostgreSQL server (role = `<db>_app`).

| Key | Name | Kind | Local port | Container App | DB / role | Owns | Source dir |
|---|---|---|---|---|---|---|---|
| `gateway` | API Management (`AZ_APIM_NAME`) | Azure API Management, Consumption tier | none (Azure only) | n/a (APIM) | - | one API per service + orchestrator, JWT validation, rate limit, size limit, correlation-id, gateway key | `infra/apim/` |
| `identity` | `identity-service` | FastAPI | 8101 | `identity-service` | `identity` / `identity_app` | users, roles, password hashes, service clients, sign-in + token audit, JWT issue, JWKS | `services/identity/` |
| `patient` | `patient-service` | FastAPI | 8102 | `patient-service` | `patient` / `patient_app` | patients, demographics, contacts, insurance ids, consents, duplicate check, search | `services/patient/` |
| `doctor_staff` | `doctor-staff-service` | FastAPI | 8103 | `doctor-staff-service` | `doctor_staff` / `doctor_staff_app` | doctors, departments, weekly availability, slots (create/block/query), staff contacts | `services/doctor_staff/` |
| `appointment` | `appointment-service` | FastAPI | 8104 | `appointment-service` | `appointment` / `appointment_app` | appointments, waiting list, check-in, no-show job, double-booking constraint | `services/appointment/` |
| `emr` | `emr-service` | FastAPI | 8105 | `emr-service` | `emr` / `emr_app` | encounters, vitals, notes + amendment history, diagnoses, allergies, lab orders, prescriptions, AI drafts, result copies | `services/emr/` |
| `lab` | `lab-service` | FastAPI | 8106 | `lab-service` | `lab` / `lab_app` | lab orders, samples, results, reference ranges, critical thresholds, critical alerts + acknowledgement | `services/lab/` |
| `pharmacy` | `pharmacy-service` | FastAPI | 8107 | `pharmacy-service` | `pharmacy` / `pharmacy_app` | drugs, stock, reorder levels, verification queue, dispenses | `services/pharmacy/` |
| `billing` | `billing-service` | FastAPI | 8108 | `billing-service` | `billing` / `billing_app` | tariff, charges, invoices, invoice PDFs (Blob), payments, claims, mock insurer | `services/billing/` |
| `bed_ward` | `bed-ward-service` | FastAPI | 8109 | `bed-ward-service` | `bed_ward` / `bed_ward_app` | wards, beds, admissions, transfers, discharges, occupancy | `services/bed_ward/` |
| `notification` | `notification-service` | FastAPI | 8110 | `notification-service` | `notification` / `notification_app` | templates, notifications, schedule (reminders), delivery status, mock SMS/email | `services/notification/` |
| `orchestrator` | `orchestrator` | FastAPI + LangGraph | 8300 | `orchestrator` | `orchestrator` / `orchestrator_app` | chat entry, LangGraph graphs, checkpoints, approval_tasks, preferences, token usage, agent event inbox, chains | `agents/orchestrator/` |
| `mcp_appointment` | `appointment-mcp` | MCP server (FastMCP) | 8201 | `appointment-mcp` | - | tools search_slots, book_appointment, reschedule, cancel | `mcp_servers/appointment_mcp/` |
| `mcp_patient_lite` | `patient-lite-mcp` | MCP server | 8202 | `patient-lite-mcp` | - | tool get_patient_contact (minimal fields) | `mcp_servers/patient_lite_mcp/` |
| `mcp_emr_read` | `emr-read-mcp` | MCP server | 8203 | `emr-read-mcp` | - | tools get_vitals, get_allergies, get_encounter, get_orders, get_results (read) + create_triage_note, save_summary_draft (draft-only writes) | `mcp_servers/emr_read_mcp/` |
| `mcp_lab` | `lab-mcp` | MCP server | 8204 | `lab-mcp` | - | tools get_result, get_reference_range, save_explanation_draft, notify_doctor | `mcp_servers/lab_mcp/` |
| `mcp_pharmacy` | `pharmacy-mcp` | MCP server | 8205 | `pharmacy-mcp` | - | tools get_prescription, check_stock | `mcp_servers/pharmacy_mcp/` |
| `mcp_billing` | `billing-mcp` | MCP server | 8206 | `billing-mcp` | - | tools get_invoice, get_charges, precheck_claim | `mcp_servers/billing_mcp/` |
| `mcp_operations_metrics` | `operations-metrics-mcp` | MCP server | 8207 | `operations-metrics-mcp` | - | tools query_metrics, get_occupancy, get_waiting_times, get_stock_alerts | `mcp_servers/operations_metrics_mcp/` |
| `concierge` | `concierge-agent` | agent (LangChain) + A2A | 8301 | `concierge-agent` | - | AG-1 booking/reschedule/cancel chat, FAQ via RAG | `agents/concierge/` |
| `triage` | `triage-agent` | agent + A2A | 8302 | `triage-agent` | - | AG-2 triage suggestion, red-flag rules | `agents/triage/` |
| `clinical_docs` | `clinical-docs-agent` | agent + A2A | 8303 | `clinical-docs-agent` | - | AG-3 encounter + discharge summary drafts | `agents/clinical_docs/` |
| `lab_results` | `lab-results-agent` | agent + A2A | 8304 | `lab-results-agent` | - | AG-4 abnormal/critical handling, explanation drafts | `agents/lab_results/` |
| `pharmacy_safety` | `pharmacy-safety-agent` | agent + A2A | 8305 | `pharmacy-safety-agent` | - | AG-5 interaction/allergy/dose/stock warnings | `agents/pharmacy_safety/` |
| `billing_insurance` | `billing-insurance-agent` | agent + A2A (self-hosted or Foundry-backed, D40) | 8306 | `billing-insurance-agent` | - | AG-6 claim pre-check, bill explanation | `agents/billing_insurance/` |
| `operations` | `operations-agent` | agent + A2A | 8307 | `operations-agent` | - | AG-7 daily brief, surge warning | `agents/operations/` |

Non-deployable parts:

| Key | Path | What |
|---|---|---|
| `common` | `common/` | shared package: config loader, JSON logger, telemetry setup, error model + taxonomy, JWT/role/scope dependencies, correlation middleware, HTTP client (timeout, retry, circuit breaker, token propagation), outbox + relay, consumer base, idempotency helpers, audit writer, failed_work helpers, patient_ref HMAC, Azure client factories, InMemoryBus + fakes |
| `guardrails` | `guardrails/` | red-flag rules, diagnosis-language filter, PII masking, injection screening, per-agent tool allow-lists |
| `rag` | `rag/` | chunk, embed, index, retrieve with citations (library, not a service) |
| `evaluation` | `evaluation/` | golden and safety sets + runner |
| `events` | `events/` | JSON Schemas per event type, examples, `topology.json` |
| `shcli` | `tools/shcli.py` | console client (login, call any API through gateway or direct, chat, approvals); the only client besides Swagger (no web UI) |
| `data` | `data/` | Faker-seeded synthetic data scripts, knowledge-base sources, KB ingest |
| `infra` | `infra/` | provision/teardown scripts, APIM, foundry_setup.py |
| `monitoring` | `monitoring/` | workbooks, query pack, alerts, runbook, error catalogue |
| `harness` | `harness/` | features.json, hooks, quality gate, verify scripts (agent-operated build harness) |

## 2. Call graph (only these edges exist; a new edge = context change first)

```
client(shcli/Swagger) --JWT--> APIM gateway --> { identity patient doctor_staff appointment emr lab pharmacy
                                                  billing bed_ward notification orchestrator }   (only APIM backends)

REST (service -> service)                    EVENTS (Service Bus; outbox -> relay -> topic -> subscription)
 every component --> identity (JWKS, token)   producer           topic              (consumers: section 5.3)
 appointment --> doctor_staff                 patient            patient-events
 notification --> patient, doctor_staff       appointment        appointment-events
 billing --> patient                          emr                emr-events
 emr --> lab                                  lab                lab-events
 orchestrator --> emr lab pharmacy billing    pharmacy           pharmacy-events
   notification patient identity              bed_ward           bed-ward-events
                                              billing            billing-events

AGENT LAYER
 orchestrator --A2A--> concierge triage clinical_docs lab_results pharmacy_safety billing_insurance operations
 orchestrator <--events-- Service Bus (agent subscriptions: orchestrator is the ONLY event consumer of the agent layer)
 agent --MCP--> mcp servers (allow-list table below) --REST--> backing services (same caller JWT)
 agent, orchestrator --> Azure OpenAI ; agents --> AI Search (RAG)
 billing_insurance --> Foundry Agent Service (BILLING_BACKEND=foundry) --MCP(public, key+JWT)--> billing-mcp
 operations-metrics-mcp --> Azure Monitor Logs (query_metrics)
 Agents never call each other and never touch a database. MCP servers call only their backing APIs.
```

### 2.1 REST edges (service to service)

Auth column: `user` = forward the caller's JWT unchanged; `svc` = service JWT from identity client-credentials with the listed scope (D15). Scopes are defined in 02.

| # | From | To | Purpose | Auth |
|---|---|---|---|---|
| R0 | every component | identity | `GET /.well-known/jwks.json` (cached), `POST /v1/auth/token` (client credentials) | none / client secret |
| R1 | appointment | doctor_staff | search free slots by department/date, validate slot + doctor on booking (read) | user |
| R2 | notification | patient | fetch patient contact + preferred channel when sending (events carry no PII) | svc `patient:contact:read` |
| R3 | notification | doctor_staff | fetch ordering doctor contact for alerts | svc `staff:contact:read` |
| R4 | billing | patient | insurance policy data for claim pre-check | user, else svc `patient:insurance:read` |
| R5 | emr | lab | fetch result values after `LabResultReady` (events carry no values) | svc `lab:results:read` |
| R6 | orchestrator | emr | execute step: save approved summary draft (kinds in D21) | user (approver's JWT) |
| R7 | orchestrator | lab | execute step: release approved patient explanation | user (approver's JWT) |
| R8 | orchestrator | pharmacy | execute step: record pharmacist decision (approve/override + reason) | user (approver's JWT) |
| R9 | orchestrator | billing | execute step: submit approved claim | user (approver's JWT) |
| R10 | orchestrator | notification | send chain/escalation messages (discharge chain, approval expiry) | svc `notify:send` |
| R11 | orchestrator | patient | read consent flag before writing a preference | user |

No other service-to-service REST edge. In particular: appointment never calls patient or notification (booking depends only on its DB, doctor_staff, cached JWKS and the outbox); pharmacy never calls emr (event data is self-sufficient, D35); lab never calls emr.

### 2.2 MCP edges (agent -> MCP server -> service) and allow-lists

An agent may call only the tools in its row (enforced in `guardrails` per-agent allow-list AND in the MCP server from the `X-Agent-Name` header, D16).

| Agent | MCP server -> tool (-> backing API) |
|---|---|
| concierge | `appointment-mcp`: search_slots, book_appointment, reschedule, cancel (-> appointment) ; `patient-lite-mcp`: get_patient_contact (-> patient) |
| triage | `emr-read-mcp`: get_vitals, get_allergies, create_triage_note (-> emr) |
| clinical_docs | `emr-read-mcp`: get_encounter, get_orders, get_results, save_summary_draft (-> emr) |
| lab_results | `lab-mcp`: get_result, get_reference_range, save_explanation_draft (-> lab), notify_doctor (-> notification) |
| pharmacy_safety | `pharmacy-mcp`: get_prescription, check_stock (-> pharmacy) ; `emr-read-mcp`: get_allergies (-> emr) |
| billing_insurance | `billing-mcp`: get_invoice, get_charges, precheck_claim (-> billing) |
| operations | `operations-metrics-mcp`: get_occupancy (-> bed_ward), get_waiting_times (-> appointment), get_stock_alerts (-> pharmacy), query_metrics (-> Azure Monitor Logs, named queries only, D23) |

The only MCP server with more than one backing API is `lab-mcp` (lab + notification) and `operations-metrics-mcp` (three services + Azure Monitor).

### 2.3 A2A edges

Only orchestrator -> agent (7 edges, one per agent, URL env `A2A_<AGENT>_URL`). Chains are sequenced by the orchestrator (never agent -> agent): discharge chain (clinical_docs -> billing_insurance -> notification step), operations brief fan-out (parallel skill calls to `operations`, then merge). Details in 06.

### 2.4 Event edges

Summarised by topic in the diagram; the full producer/consumer/filter table is section 5.3; payloads in 03.

## 3. Resolved design decisions

D1-D14 restate the fixed decisions made by the human and the lead (do not re-litigate). D15-D33 answer the cross-cutting questions. D34+ are further decisions needed for a consistent build. Anything in the spec that is silent was decided here.

### 3.1 Fixed decisions

| # | Decision | Why |
|---|---|---|
| D1 | Azure-first. Real Azure resources are the runtime (PostgreSQL, Service Bus, Azure OpenAI, AI Search, Key Vault, Blob, Application Insights). In development every component runs natively on localhost (Python 3.12 root `.venv`) against the REAL resources using `az login` (DefaultAzureCredential) + values from `.env`. Azure OpenAI may use `AOAI_API_KEY` as a fallback when set (gitignored env only, never in code/images/git/logs). No Docker engine on the dev machine: images are built in the cloud with `az acr build`; `docker-compose.yml` is written but marked UNVERIFIED here. | Matches the capstone goal (deployed platform) with the machine we have. |
| D2 | Unit tests never call Azure: SQLAlchemy on in-memory SQLite, `InMemoryBus`, fake LLM/embeddings/tool client. Tests needing live Azure are `@pytest.mark.azure`; tests needing the deployed system (gateway URL) are `@pytest.mark.e2e`. Features whose `test_cmd` needs Azure say "(live Azure)" in the description. | Fast, deterministic CI; live checks are explicit. |
| D3 | Stack for all services and agents: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, psycopg 3, uvicorn, pytest, httpx, ruff. Agents: LangChain + LangGraph. MCP: `mcp` (FastMCP), streamable HTTP, path `/mcp`, `stateless_http=True`. A2A: `a2a-sdk`. Azure: azure-identity, azure-servicebus, azure-search-documents, azure-storage-blob, azure-keyvault-secrets, azure-ai-projects, azure-monitor-opentelemetry, azure-monitor-query. No other service language. No web UI: `tools/shcli.py` + Swagger/OpenAPI per service is the client (spec 1.5). | One toolchain, one test style. |
| D4 | Models: chat deployment name from `CHAT_DEPLOYMENT` (value `gpt-6-luna`), embeddings from `EMBED_DEPLOYMENT` (value `text-embedding-3-small`, 1536 dimensions, `EMBED_DIMENSIONS=1536`). Deployment names, endpoints, regions and resource names are never hard-coded in code or context. | Value changes without code change. |
| D5 | Region, resource group and all resource names come from `.env` (`AZ_LOCATION`, `AZ_RESOURCE_GROUP`, `AZ_*_NAME`). GitHub repo URL and OIDC-vs-service-principal-secret are pending (section 10); CI/CD supports either (D30). | Human supplies values later. |
| D6 | ONE Azure Database for PostgreSQL Flexible Server, ONE database + ONE login role per component that has a DB (database-per-service is a hard invariant: no cross-service joins, no cross-service FKs, no shared role). ONE Service Bus Standard namespace (topics need Standard). Redis is NOT used (optional in spec; skipped; dashboards omit the Redis hit-rate panel). Small caches are in-process TTL caches (JWKS, Key Vault secrets, service tokens). | Simplest that satisfies the spec. |
| D7 | Gateway = Azure API Management, Consumption tier: one API per backend (10 services + orchestrator), JWT validation policy, rate limit, request-size limit, correlation-id header policy. Services ALSO validate the JWT and enforce role + patient scope themselves (defence in depth). Exposure rule and the Consumption-tier limitation are resolved in D34. | Spec 3.1, 4.4, 6.3. |
| D8 | JWT: RS256 issued by `identity-service`. Private key = Key Vault secret named by `JWT_PRIVATE_KEY_SECRET` (PEM generated by `infra/provision.sh`); public key served by identity at `GET /.well-known/jwks.json` (this URL is `JWT_PUBLIC_KEY_URL`); identity also serves `GET /.well-known/openid-configuration` (issuer + jwks_uri) so APIM `validate-jwt` can use `openid-config`. Both endpoints are unauthenticated. Claims: `iss`=`JWT_ISSUER`, `aud`=`JWT_AUDIENCE`, `sub`, `role`, `patient_id` (patient role only), `scope` (service tokens only), `iat`, `exp`, `jti`; header `kid`. Lifetimes: users `ACCESS_TOKEN_TTL_MIN` (30), service tokens `SERVICE_TOKEN_TTL_MIN` (10). No refresh tokens (re-login). Roles: patient, receptionist, doctor, nurse, lab_technician, pharmacist, billing_officer, administrator, sre; plus `service` (machine tokens only). Config keys per spec Appendix B. | Spec 6.3, Phase 4. |
| D9 | Components: 10 business services, 7 MCP servers, 7 agents, 1 orchestrator (section 1). Each agent is its own service with an A2A endpoint and agent card. Agents reach data ONLY through MCP tools, never a database. | Spec 5.1, 5.2. |
| D10 | Agents are plain Python first, A2A second: each agent has `agent.py::run(skill, input) -> output` matching 06; the orchestrator calls them in-process (`AGENT_MODE=inprocess`) until the a2a stage adds `a2a_server.py` wrappers (`AGENT_MODE=a2a`). Contracts identical in both modes. Orchestrator = LangGraph graph with `interrupt_before=['approval']`, a PostgreSQL-backed checkpointer (D22) and an `approval_tasks` table (D21). | Testable core before transport. |
| D11 | Foundry: the Billing and Insurance agent is the one hosted in Foundry Agent Service, calling an MCP tool; compared with the self-hosted implementation (D40). OPTIONAL Microsoft Agent Framework track re-implements the Operations Agent in `experiments/maf` (spec 14.5 / Phase 14 step 5). BOTH are features in the harness. | Spec 5.2, Phase 14. |
| D12 | Telemetry: `azure-monitor-opentelemetry` to workspace-based Application Insights; custom metric names, log schema and span names EXACTLY as spec 7.3 / 7.4 / 7.5; `patient_ref` = keyed HMAC pseudonym (D39); no names, phones, addresses, insurance ids, free-text notes, lab values or prompts/responses in any telemetry. | Spec 7.12. |
| D13 | Ids: every spec requirement id keeps its id, zero-padded to 3 digits in the harness (`PAT-1` -> `PAT-001`, `AG-1` -> `AG-001`, `T1` -> `TST-001`; mapping in section 7). Feature id regex `^[A-Z][A-Z0-9]{1,3}-[0-9]{3}$`. | One id space for harness and tests. |
| D14 | Shell is Git Bash on Windows Server (forward slashes); all scripts are bash or Python; synthetic data only (Faker, fixed seed, D32). Training exercise: agents give decision support only; every agent output is labelled AI-generated. | Environment constraint + spec banner. |

### 3.2 Cross-cutting decisions (the questions (a)-(s))

| # | Decision | Why |
|---|---|---|
| D15 | **(a) Service-to-service auth.** User-initiated chains forward the caller's `Authorization: Bearer <JWT>` unchanged (plus `X-Correlation-Id`, `traceparent`); the callee re-validates it, so role + patient scope + audit all apply to the real user. Calls with NO user (event consumers, schedulers, orchestrator background steps, chain steps) use a SERVICE JWT: `POST /v1/auth/token` on identity with `client_id` = component name and `client_secret` = `SERVICE_CLIENT_SECRET` (Key Vault secret `<name>-client-secret`, seeded into identity by `infra/provision.sh`); returns an RS256 JWT with `sub=svc:<name>`, `role=service`, `scope` = the client's allowed scopes (table in 02), TTL `SERVICE_TOKEN_TTL_MIN`; cached in-process and refreshed 60 s before expiry by `common.service_auth`. `require_scope('x')` guards service-only endpoints; user roles never get service scopes and a service token never satisfies `require_role`. | Real-user audit trail; least privilege; no new infra. |
| D16 | **(b) MCP caller identity + patient scope.** Every agent -> MCP call carries `Authorization: Bearer <end-user JWT>` (A2A: same header from orchestrator to agent; in-process: `caller` argument), `X-Agent-Name: <agent key>`, `X-Correlation-Id`, `traceparent`. The MCP server (1) validates the JWT with `common.auth`, (2) checks the tool against the allow-list of section 2.2 for `X-Agent-Name`, (3) checks the tool's allowed roles (declared per tool from the 05 matrix), (4) for role `patient` requires tool argument `patient_id` == JWT `patient_id`, (5) forwards the SAME JWT plus `X-Via-Agent` to the backing service, which re-enforces role + scope and writes the audit row (agent recorded in `via`). Tool arguments use `patient_id`, never `patient_ref`. Event-triggered runs (no user) use a service JWT; only tools flagged `service_ok` in 06 accept `role=service`. Write tools additionally require `confirmed=true` where 06 says so. | Agent never receives data the user could not see (spec 5.3). |
| D17 | **(c) Scheduling.** Table-based scheduler loops, no Service Bus scheduled messages. Notification: table `scheduled_notifications` (appointment_id, kind `reminder_24h`/`reminder_2h`, send_at, status pending/sent/failed/cancelled, attempts, next_attempt_at; UNIQUE (appointment_id, kind, slot_start)). Rows created when `AppointmentBooked` is consumed (offsets `REMINDER_OFFSETS_MIN`=`1440,120`, rows whose send_at is already past are skipped), replaced on Rescheduled, cancelled on Cancelled. Loop every `SCHEDULER_INTERVAL_SEC` (30) picks due rows `FOR UPDATE SKIP LOCKED` (ignored on SQLite), sends via the mock provider, stores delivery status, retries up to `NOTIFY_MAX_ATTEMPTS` (3) with exponential backoff, then `failed_work`. No-show job: same loop pattern in `appointment-service`: BOOKED appointments with `slot_end + NO_SHOW_GRACE_MIN` (30) < now and no check-in -> NO_SHOW, metric `sh.appointments.noshow`, event `AppointmentNoShow`. Lab uses the same loop for critical-ack deadlines (D20). Schedulers and relays run in-process, so those services keep min replicas 1 (section 6). | Cancellable, testable on SQLite, restart-safe (T3). |
| D18 | **(d) Audit.** Every service with restricted data has an append-only `audit_log` table (columns: audit_id, ts, actor_sub, actor_role, via (agent or null), action `read`/`write`/`deny`, resource_type, resource_id, patient_ref, purpose, outcome, correlation_id, trace_id, source_ip). Written by `common.audit.record()` inside the same DB transaction as the operation; the DB role has INSERT + SELECT only on it (D26); no update/delete code path exists. Each record ALSO emits one log line with `audit=true` (no PII: ids, roles, patient_ref only) which reaches Log Analytics through console/App Insights and feeds dashboard 6. Identity owns sign-in/token/failed-login audit (spec 4.1). Read access: `GET /v1/audit` on each service, role `administrator` only (SRE has no access); the audit dashboard is restricted by workbook RBAC to security/compliance. Operational telemetry retention 30 days; audit tables are kept (retention + deletion procedure documented in the design note). 403 denials are audited by the denying service (`action=deny`, metric `sh.auth.failures`). | Spec 6.3, 7.12; simplest store that is separate from telemetry. |
| D19 | **(e) failed_work + re-drive.** Every service created from the template has a `failed_work` table (id, kind `event`/`notification`/`approval`/`job`, ref, error_code, detail (no PII), envelope_json (events only: events carry ids, no PHI), attempts, status `failed`/`resolved`/`discarded`, created_at, resolved_at) and the endpoints `GET /v1/admin/failed-work`, `POST /v1/admin/failed-work/{id}/redrive`, `POST /v1/admin/failed-work/{id}/discard` (roles administrator, sre; list shows no payload). Used by: consumers (doctor_staff, emr, lab, pharmacy, billing, notification, orchestrator) for dead-lettered events, notification for failed sends, orchestrator for expired approvals; the other services keep the (empty) table for uniformity. Consumer base: permanent errors (malformed envelope, schema violation) -> dead-letter at once; transient errors -> abandon (broker redelivers) until `delivery_count >= EVENT_MAX_DELIVERY` (5) -> dead-letter; in both cases write `failed_work` + metric `sh.events.dead_lettered` BEFORE dead-lettering. Re-drive = re-run the original operation from the stored envelope (idempotent consumers make this safe); success -> `resolved`. Malformed messages cannot be re-driven: only `discard` with a reason. `tools/dlq_replay.py` lists/purges a subscription DLQ for operators. | Spec Phase 15 step 4; no separate worker. |
| D20 | **(f) Critical lab alert.** Lab entering a result commits result + `critical_alerts` row (alert_id, order_id, doctor_id, detected_at, acknowledged_at, acknowledged_by_role, status sent/acknowledged/late) + outbox `CriticalLabValueDetected` in ONE transaction (event published <= 5 s after commit; the relay is nudged on commit). Two idempotent notifiers, first one wins: (1) `lab-results-agent` tool `notify_doctor` (spec scenario 3), (2) `notification-service` consuming `CriticalLabValueDetected` (deterministic fallback, so the 1-minute SLO never depends on an LLM). Both use idempotency key `critical-<alert_id>` on `POST /v1/notifications`; delivery status is stored by notification-service (that record is the "delivery recorded" evidence). Acknowledgement: the doctor calls `POST /v1/lab/critical-alerts/{id}/ack` (role doctor) -> `acknowledged_at` + role stored, metric `sh.lab.critical_alerts{status=acknowledged}`. Metric `status=sent` is counted at detection; `status=late` is counted once by the Lab scheduler loop when `now - detected_at > CRITICAL_ACK_TARGET_MIN` (10) and not acknowledged; the same step publishes `CriticalLabValueOverdue` (notification re-sends it marked URGENT to the ordering doctor) and drives the Sev 1 "critical lab alert late" alert; human escalation to the clinical lead is by that alert's action group (runbook). Delivery-latency SLI (<= 60 s) = log events `critical_alert.detected` (lab) joined to `notification.delivered` (notification) on `alert_id` (07). | Spec 2.1 LAB-1, 7.7, 7.8, scenario 3. |
| D21 | **(g) Approval queue.** Lives in the orchestrator DB table `approval_tasks` (task_id, run_id=LangGraph thread_id, agent, action_kind, required_role, patient_id, draft_ref, status pending/approved/rejected/expired, created_at, due_at, decided_by_sub, decided_role, decided_at, reason). action_kind -> required_role: `encounter_summary`, `discharge_summary`, `lab_explanation_release` -> doctor; `pharmacy_warning_decision` -> pharmacist (approve or override WITH reason); `claim_submission` -> billing_officer; `triage_red_flag_ack` -> nurse. Endpoints on orchestrator: `GET /v1/approvals?role=` (own role queue), `POST /v1/approvals/{task_id}/decision` (approve/reject + optional reason + edited draft); the decision call's JWT is the approver's and is the one used by the execute step (R6-R9). Timeout owner = orchestrator scheduler loop: `due_at = created_at + APPROVAL_TIMEOUT_MIN` (30); at expiry status `expired`, error code `APPROVAL_EXPIRED`, metric `sh.agent.approvals{outcome=expired}`, `failed_work` row (re-drive creates a fresh task), and an escalation message to role `administrator` via Notification (R10). Span `approval.wait`, metric `sh.agent.approval_wait_ms` on decide/expire. Nothing is executed on reject or expiry. | Spec 5.4, Phase 14 step 2. |
| D22 | **(h) Memory.** Short-term: LangGraph `PostgresSaver` (package `langgraph-checkpoint-postgres`) in database `orchestrator`; its tables are created by the `migrate` step (`python -m agents.orchestrator.checkpoint_setup`); tests use `MemorySaver`; selector = `DATABASE_URL` scheme. Long-term: table `patient_preferences` (patient_id PK, language, reminder_channel, consent_ok_at, updated_at) in the orchestrator DB, non-clinical only, written ONLY after the patient states the preference in chat and the patient consent flag is true (R11); approved summaries are long-term memory = the approved record in EMR (never copied elsewhere). Conversation text is not persisted beyond checkpoints; checkpoint rows are purged after `CHECKPOINT_RETENTION_DAYS` (7) by the orchestrator scheduler. | Spec 5.2 Memory. |
| D23 | **(i) Operations metrics source.** `operations-metrics-mcp` mixes two sources and every tool result carries `source={kind: service_api|monitor_query, ref}` so each brief figure traces to a query: `get_occupancy` -> bed_ward `GET /v1/beds/occupancy`; `get_waiting_times` -> appointment `GET /v1/appointments/waiting-times` (also returns no-show rate/risk inputs); `get_stock_alerts` -> pharmacy `GET /v1/stock?below_reorder=true`; `query_metrics(name, window)` -> Azure Monitor Logs (`azure-monitor-query` `LogsQueryClient` on `LAW_WORKSPACE_ID`, role Log Analytics Reader) running ONLY named queries from a registry `queries.py` (names = the `sh.*` custom metrics + `failure_rate`, `p95_latency`, `agent_runs`; arguments validated; aggregates only; no free KQL). Role needed: administrator (human) or service token with scope `ops:read`. | Figures must be reproducible; no free KQL for an LLM. |
| D24 | **(j) Outbox relay.** In-process asyncio background task per producing service (started in the FastAPI lifespan), not a separate worker: polls table `outbox` every `OUTBOX_POLL_MS` (500) in batches of `OUTBOX_BATCH` (50) using `FOR UPDATE SKIP LOCKED`, wakes immediately on commit via an in-process `asyncio.Event` nudge, publishes with `message_id=event_id` and application property `event_type`, wraps each in span `event.publish`, marks `sent_at`; failures keep the row `pending`, increment `attempts`, error code `EVENT_PUBLISH_FAILED`; rows with `attempts >= 10` raise a `failed_work` row. Multiple replicas are safe (skip-locked + broker duplicate detection on `message_id`). Producers run min replicas 1. | One less deployable; spec Phase 8. |
| D25 | **(k) Idempotency.** POST writes: header `Idempotency-Key` (client-generated UUID) is REQUIRED on `POST /v1/appointments`, `POST /v1/dispense`, `POST /v1/payments`, `POST /v1/notifications`, `POST /v1/lab/orders/{id}/results` (400 `VALIDATION_ERROR` when missing) and optional elsewhere. Table `idempotency_keys` (key, actor_sub, method, route, request_hash, status_code, response_json, created_at; UNIQUE (key, actor_sub, method, route); kept 24 h): same key + same hash -> stored response replayed (header `Idempotent-Replay: true`); same key + different hash -> 422 `IDEMPOTENCY_KEY_REUSED`. `shcli` and MCP tools generate keys (MCP: hash of run_id + tool + args). Events: separate mechanism: table `processed_events` (event_id, consumer, processed_at; PK (event_id, consumer)) written in the SAME transaction as the handler effect; duplicates are acknowledged and ignored. | Retries after timeouts must not double-book/pay/send; at-least-once events. |
| D26 | **(l) DB roles, secrets, migrations.** `infra/provision.sh` (as `PG_ADMIN_USER`) creates each database and login role `<db>_app` with a generated password; stores Key Vault secrets `<db-with-hyphens>-db-password` and `<db-with-hyphens>-db-url` (e.g. `bed-ward-db-url`; URL form `postgresql+psycopg://<role>:<pw>@<host>:5432/<db>?sslmode=require`); admin password in `pg-admin-password`. Container Apps reference them as secret `db-url` -> env `DATABASE_URL`. Locally `scripts/fetch_secrets.sh` writes `DATABASE_URL_<KEY>` lines (e.g. `DATABASE_URL_BED_WARD`) into `.env.generated`; `run_local.sh` exports the right one as `DATABASE_URL` per component. Migrations: Alembic per component in `<dir>/migrations/`, run with the ADMIN login (so tables are owned by admin) and each initial migration ends with `common.db.grant_app_role()` (SELECT/INSERT/UPDATE/DELETE on all tables, INSERT+SELECT only on `audit_log`; no-op on SQLite). Order (any cross-DB dependency is nil, order is for determinism): identity, patient, doctor_staff, appointment, emr, lab, pharmacy, billing, bed_ward, notification, orchestrator. Runner: `scripts/migrate.sh [key\|all]` (local, admin creds from Key Vault) and the Container Apps Job `migrate` in CI (D30). Services never create tables at startup. | Roles cannot alter schema or rewrite audit rows; one controlled pipeline step. |
| D27 | **(m) Monitoring as code.** Files under `monitoring/`: `workbooks/0N-<name>.json` (6 workbook templates, one per spec 7.6 dashboard, params time range + service), `queries/*.kql` + `queries/pack.json` (the 6 reference queries of 7.10 + at least 5 own: slowest endpoints, saga progress, approvals waiting, outbox backlog, token cost by agent), `alerts/*.json` (one file per alert of 7.7: name, kind metric\|scheduled_query\|availability, severity, window, frequency, condition or KQL, runbook anchor), `action_group.json`, `runbook.md`, `error_catalogue.md`. Applied idempotently (create-or-update by name) by `scripts/apply_monitoring.sh` using `az monitor ...` and one ARM wrapper template `monitoring/workbook.arm.json` (`az deployment group create`). Action group built from `ALERT_EMAIL` + `TEAMS_WEBHOOK_URL`. | Repeatable (success criterion 1.7); no portal clicking. |
| D28 | **(n) Local dev loop.** `scripts/run_local.sh start [keys...]\|stop\|status\|logs <key>`: loads `.env` then `.env.generated` (later wins), activates `.venv`, starts each selected component with `uvicorn <module>:app --port <port>` in the background (pid files `.run/pids/<key>.pid`, logs `.run/logs/<key>.log`), sets `ENV_NAME=local`, per-component `DATABASE_URL`, `PORT`, `SERVICE_NAME`, and `*_URL` vars to `http://localhost:<port>`, waits for `/health`, then `/ready`, prints a table. Start order = section 1 order (identity first). Default `start` = ten services + orchestrator; MCP servers and agents are started with `start mcp agents` (or `all`); agents also run in-process inside the orchestrator when `AGENT_MODE=inprocess`. All local processes use real Azure resources (D1). There is no local APIM: locally `shcli` calls components directly; `shcli --gateway` uses `GATEWAY_URL` for deployed runs. | Spec Phase 9 intent without Docker. |
| D29 | **(o) APIM as code.** `infra/apim/`: `deploy_apim.sh` (idempotent; reads `.env`), `apis.json` (api id, gateway path prefix, backend env var, OpenAPI source `services/<key>/openapi.json`), `policies/global.xml`, `policies/api.xml` (template), `named_values.json`. APIs imported with `az apim api import` (OpenAPI), policies applied with `az rest` PUT; named values `gateway-key` (Key Vault reference via APIM system identity, role Key Vault Secrets User), `jwt-issuer`, `jwt-audience`, `rate-limit-per-min` (`RATE_LIMIT_PER_MIN`, 120), `max-request-bytes` (`MAX_REQUEST_BYTES`, 1048576). Inbound policy order: size check (413 when Content-Length > limit) -> `validate-jwt` (`openid-config` = identity openid-configuration, required claims `aud`, `iss`; 401 otherwise) -> `rate-limit-by-key` on caller ip + sub -> set `X-Correlation-Id` (`exists-action=skip`, value `c-<RequestId>`) -> set `X-Gateway-Key` (D34) -> strip the gateway path prefix. Outbound: echo `X-Correlation-Id`. App Insights logger with W3C correlation so APIM emits the `gateway.request` telemetry and passes `traceparent`. Unauthenticated routes: `identity` `/v1/auth/login`, `/.well-known/*` only. | Spec Phase 4 step 4. |
| D30 | **(p) CI/CD works with OIDC or SP secret.** `.github/workflows/ci.yml` (PR: ruff, `pytest -m "not azure and not e2e"` incl. contract tests, pip-audit, workflow/yaml lint) and `deploy.yml` (push to main + manual: same checks, then Azure login, per-changed-component `az acr build` tagged git sha, image scan, migrate job, deploy new revision, smoke, shift traffic, auto-rollback, e2e smoke). Login step is selected by the repository variable `AZURE_AUTH_MODE`: `oidc` -> `azure/login@v2` with `client-id/tenant-id/subscription-id` from repo variables and `permissions: id-token: write`; `sp` -> `azure/login@v2` with `creds: ${{ secrets.AZURE_CREDENTIALS }}`. Both jobs use `vars.AZURE_*`/`secrets.*` only (no values in repo). Image scan: Trivy on the image pulled from ACR by the runner (runner has Docker). Deploy identity roles: section 5.2. Pipeline stages: section 6.3. | Human has not chosen yet (D5). |
| D31 | **(q) Foundry agent creation.** `infra/foundry_setup.py` (azure-ai-projects, DefaultAzureCredential, `FOUNDRY_PROJECT_ENDPOINT`): creates-or-updates the agent named `billing-insurance-foundry` (model = `CHAT_DEPLOYMENT`, instructions from `agents/billing_insurance/prompts/foundry_instructions.md`, MCP tool -> `FOUNDRY_MCP_URL`, headers `X-Gateway-Key`) and prints `FOUNDRY_AGENT_ID=...`, which `scripts/set_env.py` appends to `.env.generated`. | One idempotent script; id is a generated value, not a secret. |
| D32 | **(r) Synthetic data.** `data/seed_all.py` with `SEED=20261217` (Faker + `random.Random(SEED)`), seeded THROUGH the public APIs (bootstrap admin from `SEED_PASSWORD`) so outbox/events/audit run as in production. Volumes: 200 patients; 8 departments (Dermatology, General Medicine, Cardiology, Orthopaedics, Paediatrics, ENT, Gynaecology, Emergency); 20 doctors with weekly availability; 14 days of 30-minute slots ahead; 60 drugs with 20 interaction pairs, allergy classes and dose ranges; 40 lab tests with reference ranges and critical thresholds; 5 wards x 8 beds = 40 beds; 40 tariff entries; users: 1 per persona (9) + 10 patient users bound to the first 10 patients; service clients for 10 services + orchestrator; 30 knowledge-base documents in `data/kb/` (FAQ 6, visiting policy 2, triage protocol 5, drug interaction and dosage 8, lab reference 5, tariff and claim rules 4; each with `source` and `url` front matter; public or written-synthetic text). `data/canaries.json` holds 5 synthetic names, phones and note strings used as search canaries by the telemetry-privacy test. | Reproducible; spec Phase 1 step 5. |
| D33 | **(s) Pinning.** All dependencies pinned with `==` in `requirements/{base,services,mcp,agents,dev}.txt` (generated once from a validated venv by `scripts/pin.sh`; changed only by an explicit commit); root `.venv` installs all; each image installs `base` + its kind. Base image tag pinned to an exact `python:3.12.<patch>-slim`. CI runs `pip-audit`. No `latest` tags anywhere (images are `<acr>/<component>:<git-sha>`). | Spec 4.4 container standard. |

### 3.3 Further decisions

| # | Decision | Why |
|---|---|---|
| D34 | **Gateway reachability and exposure.** APIM Consumption has no VNet integration and cannot reach an internal-ingress Container App (spec Phase 10 step 2 anticipates "external only for the gateway backend as needed"). Rule: the 11 APIM backends (10 services + orchestrator) and `billing-mcp` (needed by Foundry, D40) have ingress `external` in Azure; all other MCP servers and all 7 agents have ingress `internal`. External apps are locked to the gateway: every request except `/health`, `/ready`, `/.well-known/*` must carry `X-Gateway-Key` equal to `GATEWAY_SHARED_KEY` (Key Vault secret `gateway-shared-key`; enforced by `common.middleware` when `ENFORCE_GATEWAY_KEY=true`, default true in Azure and false locally) AND a valid JWT. APIM injects the key; `common.http.ServiceClient` attaches it on every internal call, so service-to-service and MCP-to-service calls keep working; Foundry's MCP tool config carries it as a static header. Clients use only the APIM URL (`GATEWAY_URL`); backend FQDNs are never documented to clients. If the human wants literal internal-only ingress, APIM must move to a VNet-capable tier and the Container Apps environment into a VNet (cost + time): recorded in section 10. | Satisfies "only the gateway is public" in effect on the chosen tier. |
| D35 | **Event topology and self-sufficient events.** One topic per producing service (`patient-events`, `appointment-events`, `emr-events`, `lab-events`, `pharmacy-events`, `bed-ward-events`, `billing-events`; identity, doctor_staff, notification publish nothing); one subscription per consuming component named after it (agents: `<agent-name>`, consumed by the orchestrator, D36); SQL filter on application property `event_type` so a consumer only receives what it handles; unknown event types are completed and ignored (forward compatibility). Event `data` carries ids and structured non-free-text fields sufficient for every consumer in 5.3 (e.g. `PrescriptionIssued.items` = list of `{drug_id, dose_mg, frequency_per_day, days, quantity}`; `LabResultReady.tests` = test codes; `PatientDischarged` carries `admitted_at`, `discharged_at`, `ward_type`), so consumers need REST only where PII/PHI values are needed (R2-R5). Events added to the spec catalogue (full list and fields in 03): `AppointmentNoShow` (appointment), `CriticalLabValueOverdue` (lab), `AdmissionCancelled` (bed_ward). Consumers added to the spec table: billing on `LabResultReady` (spec Phase 7 step 1), `billing-insurance-agent` on `InvoiceGenerated` (discharge chain stage B, D43). | Spec 4.2/4.3 + Phases 7-8; fewer sync edges. |
| D36 | **Agents consume events only through the orchestrator.** The orchestrator runs one consumer per agent subscription (section 5.3), stores each event in `agent_event_inbox` (idempotent on event_id), and starts the matching orchestrator graph run (service JWT, D15) that calls the agent via A2A/in-process: `lab_results` <- LabResultReady, CriticalLabValueDetected; `pharmacy_safety` <- PrescriptionIssued; `clinical_docs` <- EncounterClosed; `billing_insurance` <- InvoiceGenerated; `operations` <- appointment/check-in/stock/admission events (only to trigger a rate-limited `surge_check`, at most one per `SURGE_CHECK_MIN_INTERVAL_SEC`=300). Agents never hold a Service Bus connection. | Spec 4.2 lists agents as consumers; keeps agents transport-agnostic. |
| D37 | **Naming and URLs.** Env var per component URL: `<KEY>_URL` for services/orchestrator (`IDENTITY_URL`, `PATIENT_URL`, `DOCTOR_STAFF_URL`, `APPOINTMENT_URL`, `EMR_URL`, `LAB_URL`, `PHARMACY_URL`, `BILLING_URL`, `BED_WARD_URL`, `NOTIFICATION_URL`, `ORCHESTRATOR_URL`), `MCP_<KEY>_URL` incl. `/mcp` (`MCP_APPOINTMENT_URL`, `MCP_PATIENT_LITE_URL`, `MCP_EMR_READ_URL`, `MCP_LAB_URL`, `MCP_PHARMACY_URL`, `MCP_BILLING_URL`, `MCP_OPERATIONS_METRICS_URL`), `A2A_<AGENT>_URL` (`A2A_CONCIERGE_URL`, `A2A_TRIAGE_URL`, `A2A_CLINICAL_DOCS_URL`, `A2A_LAB_RESULTS_URL`, `A2A_PHARMACY_SAFETY_URL`, `A2A_BILLING_INSURANCE_URL`, `A2A_OPERATIONS_URL`). Locally `http://localhost:<port>`; in Azure `https://<container-app>.<CAE default domain>` (external apps) or `https://<container-app>.internal.<CAE default domain>` (internal apps), written by `scripts/deploy.sh` into app env. Agent card at `/.well-known/agent-card.json`, A2A endpoint `/a2a`. | One rule, derivable. |
| D38 | **Time.** Everything stored and exchanged is UTC (`...Z`); slots are UTC instants. `HOSPITAL_TZ` (default `Asia/Kolkata`) is used only to define weekly availability, working hours for the after-hours access rule (`WORKING_HOURS_START`=08:00, `WORKING_HOURS_END`=20:00 local) and the daily brief time. Tests inject a fake clock (`common.clock.now()`). | Avoids DST/naive-time bugs. |
| D39 | **patient_ref.** `patient_ref = "p_" + first 12 hex of HMAC-SHA256(PATIENT_REF_HMAC_KEY, patient_id)`, computed only by `common.privacy.patient_ref()`; used in event envelopes, log field `patient_ref`, span attributes and audit rows. Metric dimensions never carry it. `patient_id` (internal id) appears only in API paths/bodies, DB rows and event `data` (never in logs/metrics/spans). Key is a Key Vault secret `patient-ref-hmac-key`, same value in every component. | Spec 7.4, 7.12, 6.1. |
| D40 | **Billing agent autonomy and Foundry hosting.** Spec 5.1 gives the Billing and Insurance Agent L2 (officer approves claim submission); pre-check findings and bill explanations are advisory (L1-style, no side effect), claim submission is the approval task `claim_submission`. `billing-insurance-agent` has one contract and two backends selected by `BILLING_BACKEND=local\|foundry`: `local` = LangChain agent calling `billing-mcp` over MCP; `foundry` = the Foundry agent `billing-insurance-foundry` (D31) run through azure-ai-projects with an MCP tool pointing at the PUBLIC `billing-mcp` URL `FOUNDRY_MCP_URL`; per-run headers pass the caller's `Authorization` bearer and `X-Agent-Name`, the static header carries `X-Gateway-Key`. When `BILLING_BACKEND=foundry` and the Foundry call fails the service falls back to `local` and records `fallback=true` (not silent). `scripts/compare_foundry.py` runs the same 10 requests on both and writes latency, token, cost-estimate and observability notes to `docs/foundry_comparison.md`. | Spec Phase 14 step 4; contract never changes (same idea as D10). |
| D41 | **Resilience defaults** (`common.http.ServiceClient`, env-tunable): timeout `HTTP_TIMEOUT_SEC`=5; retries `HTTP_RETRIES`=2 with exponential backoff base 0.2 s + jitter, only on GET and on POST that carry an Idempotency-Key, only for 502/503/504/timeouts/connection errors; circuit breaker per target host: opens after `CB_FAILURE_THRESHOLD`=5 consecutive failures, half-open after `CB_RESET_SEC`=30, emits log event `circuit.open`; error codes `DEP_TIMEOUT`/`DEP_UNAVAILABLE`. LLM calls: `LLM_TIMEOUT_SEC`=30, 2 retries on 429/timeout with backoff, errors counted in `sh.llm.errors`. Booking must keep working when notification, billing, emr, lab, pharmacy, bed_ward or the agent layer are down. | Spec 2.3, 4.4. |
| D42 | **Contracts.** Each service exports its OpenAPI to `services/<key>/openapi.json` (`scripts/export_openapi.py`, committed, checked for drift by a test); event schemas are JSON Schema files `events/schemas/<EventType>.json` (+ `events/examples/<EventType>.json`) validated by the outbox relay before publish and by the consumer base on receipt; contract tests: each consumer test loads the producer's schema + example and runs the handler; each provider test checks responses against its OpenAPI. Error body (02): `{"error":{"code","message","correlation_id"}}`, codes from the 7.9 taxonomy plus those in 02. | Spec 4.4 Quality, 10.1. |
| D43 | **Saga (choreography) and compensation.** Admission -> discharge -> invoice: `PatientAdmitted` (billing opens charge ledger, emr links admission, notification informs) -> daily stay charges are computed by billing at discharge from `admitted_at/discharged_at` + `ward_type` (no daily jobs) and from `MedicationDispensed`/`LabResultReady`/`EncounterClosed` charges -> `PatientDischarged` -> billing builds invoice, stores PDF in Blob, publishes `InvoiceGenerated` -> notification + `billing-insurance-agent` chain stage B. Compensation for a cancelled admission: `POST /v1/admissions/{id}/cancel` (allowed only before discharge and while no invoice exists, else 409 `ADMISSION_NOT_CANCELLABLE`) frees the bed and publishes `AdmissionCancelled`; billing voids that admission's pending charges; emr marks the admission link cancelled. Discharge chain in two stages sharing `correlation_id = c-adm-<admission_id>`: stage A (doctor requests summary in chat) clinical_docs draft -> approval -> save; stage B (on `InvoiceGenerated` type `ipd`) billing_insurance pre-check + explanation -> notification step (R10) with bill explanation + discharge instructions. `shcli` + the dashboard "saga progress" query follow the correlation id. | Spec Phase 8 step 4, scenario 4. |
| D44 | **LLM usage rules.** Temperature 0; structured output with Pydantic models (`with_structured_output`); `AOAI_API_VERSION` from config; per-call cap `MAX_TOKENS_PER_REQUEST` (default 2000 completion tokens); per-agent daily budget `DAILY_TOKEN_BUDGET` (default 200000 tokens) tracked in orchestrator table `token_usage(day, agent, tokens)`; exceeding it blocks with guardrail rule `token_budget` (metric `sh.agent.guardrail_blocks`) and the orchestrator returns a friendly failure; agent tests use `FakeLLM`; embeddings via `EMBED_DEPLOYMENT` with fake embeddings in unit tests. Only the fields a task needs are sent to the model; names/contacts replaced by references (PII masking, 06). | Spec 5.3, 7.9 cost controls. |
| D45 | **Data-plane networking and developer access.** PostgreSQL, Key Vault, Service Bus, Storage, AI Search, AOAI are reachable publicly with Entra RBAC (PG with password) and firewall rules: PG allows Azure services + the developer's current public IP (`infra/provision.sh` and `scripts/allow_my_ip.sh` add it; re-run when it changes). Private endpoints are a stretch (not built). The developer principal (signed-in `az` user) receives the data-plane roles of section 5.2 from `provision.sh`. TLS everywhere (`sslmode=require`). | Spec 6.3 stretch note; dev loop needs it. |
| D46 | **Access model.** Deny by default. Staff roles act on any patient within the role's matrix rights (spec 6.2; matrix and per-endpoint rules in 05, no doctor-patient assignment table); role `patient` is limited to own records through JWT `patient_id`; `service` tokens only through `require_scope`. SRE sees telemetry only and has no business-API access except `/v1/admin/failed-work` (no payload). Role checks are `require_role(...)` dependencies in `common.auth`; patient scope is `common.auth.require_patient_scope(patient_id)`. | Spec 6.2 "services enforce the matrix". |
| D47 | **Health and readiness.** `GET /health` (no dependencies, 200 `{"status":"ok","service":"<name>"}`), `GET /ready` (200 `{"status":"ready","checks":{...}}` or 503): database `SELECT 1`; Service Bus (components that publish/consume: last relay or receive success within 60 s, or a fresh connection test cached 30 s); Key Vault (secret read cached 60 s, only for components that read KV at runtime). Container probes: liveness `/health`, readiness `/ready`, startup `/health`. | Spec 4.4. |
| D48 | **Operations brief and surge.** Daily brief generated by the orchestrator scheduler at `OPS_BRIEF_TIME` (local `HOSPITAL_TZ`, default 07:30) and on demand (`POST /v1/operations/brief`, administrator): parallel fan-out of the `operations` skills (occupancy, waiting times, stock alerts, no-show risk, platform health) then a merge step; the result is stored (orchestrator table `ops_briefs`) with `figures[]` each holding its `source` (D23). Surge rule is deterministic code (not LLM): occupancy ratio >= `SURGE_OCCUPANCY_RATIO` (0.85) or p90 OPD wait > `SURGE_WAIT_MS`; the LLM only phrases recommendations. | Spec AG-7 "every figure traces to a metric or query". |
| D49 | **Env files and secrets.** `.env` = human-provided keys and names (never committed, never read by agents; `.env.example` committed with names only). `.env.generated` = written by `infra/provision.sh`, `scripts/fetch_secrets.sh`, `scripts/set_env.py` (resource URLs, DB URLs, generated keys, `FOUNDRY_AGENT_ID`); gitignored; contains secrets, treat as secret. Later file overrides earlier. In Azure, secrets live in Key Vault and are injected as Container Apps secrets with Key Vault references + the app's managed identity; no secret in images, repo, logs or workflow files. Scripts print env var NAMES only, never values. | Spec 6.3. |
| D50 | **Service template.** `services/_template/` (FastAPI app, `/health`, `/ready`, `/v1` router, session, Alembic, outbox + processed_events + idempotency_keys + failed_work + audit_log tables, Dockerfile, README, tests) is copied by `scripts/create_service.py <key> <port>`; every service starts from it. Tests dir per service = `services/<key>/tests/`; test names carry the feature id (`test_PAT_001_*`). | Spec Phase 3. |

### 3.4 Additions needed in other context files

These items are decided here and must be reflected (not contradicted) in the named file.

- In 02-api-contracts.md: `POST /v1/auth/token` (client credentials), `GET /.well-known/jwks.json`, `GET /.well-known/openid-configuration`; service-client scope table (at least `patient:contact:read`, `patient:insurance:read`, `staff:contact:read`, `lab:results:read`, `notify:send`, `ops:read`, plus the read/draft scopes the orchestrator's event-triggered agent runs need for `service_ok` tools); `GET /v1/audit` on every service; `GET /v1/admin/failed-work` + `redrive` + `discard`; `POST /v1/lab/critical-alerts/{id}/ack`; `POST /v1/admissions/{id}/cancel`; `GET /v1/beds/occupancy`; `GET /v1/appointments/waiting-times`; `GET /v1/stock?below_reorder=true`; orchestrator `GET /v1/approvals`, `POST /v1/approvals/{task_id}/decision`, `POST /v1/operations/brief`, chat endpoint; `Idempotency-Key` rules (D25); `X-Gateway-Key`, `X-Correlation-Id`, `X-Via-Agent`, `X-Agent-Name` headers; `/health` and `/ready` bodies (D47); error body (D42).
- In 03-events.md: topics, subscriptions, filters, TTL/max delivery of section 5.3; new events `AppointmentNoShow`, `CriticalLabValueOverdue`, `AdmissionCancelled`; added consumers (D35); self-sufficient `data` fields (D35); envelope identical to spec 4.3 with `patient_ref` null for events without a patient.
- In 04-data-models.md: tables `outbox`, `processed_events`, `idempotency_keys`, `failed_work`, `audit_log` (columns in D18/D19/D24/D25) in every service; `scheduled_notifications` (D17); `critical_alerts` (D20); orchestrator tables `approval_tasks`, `patient_preferences`, `agent_event_inbox`, `token_usage`, `ops_briefs` + checkpointer tables (D21, D22, D36, D44, D48).
- In 05-domain-rules.md: RBAC matrix per endpoint/tool (D46), `service_ok` flags (D16), thresholds `NO_SHOW_GRACE_MIN`, `CRITICAL_ACK_TARGET_MIN`, surge ratios (D48), approval role map (D21), no-show and double-booking rules.
- In 06-agents.md: skills/IO per agent, `service_ok` tool list, allow-lists of section 2.2, agent card path (D37), event-to-run routing (D36), discharge chain stages (D43), foundry backend contract (D40), guardrail rule names.
- In 07-observability.md: span/metric/log catalogue exactly per spec 7.3-7.5; log events `critical_alert.detected`, `notification.delivered`, `circuit.open`, `access.denied`; dashboard panels without Redis (D6); alert and SLO definitions; query registry names (D23); no-PII canaries (D32).

## 4. Environment variables

`S` = secret: Key Vault in Azure (Container Apps secret via Key Vault reference), `.env`/`.env.generated` locally (gitignored). Everything else is plain config. Source: `.env` = human-provided; `.env.generated` = scripts (D49); `KV` = Key Vault; `app env` = Container App env set by `scripts/deploy.sh`. `.env.example` (committed) lists every name here with no values. `common.config` fails fast naming every missing REQUIRED key for the calling component and has no defaults for secrets.

### 4.1 Common (every component)

| Name | Used by | Source | Description (default) |
|---|---|---|---|
| `SERVICE_NAME` | all | app env / run_local | component name of section 1 (`appointment-service`); log field `service`, cloud role name |
| `OTEL_SERVICE_NAME` | all | app env | defaults to `SERVICE_NAME` |
| `ENV_NAME` | all | app env / run_local | `local`, `azure` or `test` (`test` forces in-memory backends, D2) |
| `LOG_LEVEL` | all | .env | `INFO` |
| `PORT` | all | run_local / app env | section 1 port locally; 8000 in Azure |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` (S) | all | KV `appinsights-cs` | telemetry sink; empty => telemetry no-op (tests) |
| `OTEL_TRACES_SAMPLER_ARG` | all | .env | trace sample ratio (`1.0`; lower for cost control, section 6.5) |
| `KEYVAULT_URL` | all that read KV at runtime (identity, APIM script, scripts) | .env.generated | Key Vault URI |
| `HOSPITAL_TZ`, `WORKING_HOURS_START`, `WORKING_HOURS_END` | availability, audit rules, brief | .env | `Asia/Kolkata`, `08:00`, `20:00` (D38) |
| `PATIENT_REF_HMAC_KEY` (S) | all | KV `patient-ref-hmac-key` | key for `patient_ref` (D39) |

### 4.2 Auth and gateway

| Name | Used by | Source | Description |
|---|---|---|---|
| `JWT_ISSUER`, `JWT_AUDIENCE` | all, APIM | .env | token `iss` / `aud` (example values `smarthospital-identity`, `smarthospital-api`) |
| `JWT_PUBLIC_KEY_URL` | all except identity | .env.generated / app env | `<IDENTITY_URL>/.well-known/jwks.json` (D8) |
| `JWT_PRIVATE_KEY_SECRET` | identity | .env | Key Vault secret name holding the PEM (`jwt-private-key`) |
| `JWT_PRIVATE_KEY_PEM` (S) | tests only | test fixtures | generated per test run; never set in Azure |
| `ACCESS_TOKEN_TTL_MIN`, `SERVICE_TOKEN_TTL_MIN` | identity | .env | `30`, `10` |
| `SERVICE_CLIENT_SECRET` (S) | the 10 services + orchestrator (components that make no-user calls or fetch tokens) | KV `<component-name>-client-secret` | client-credentials secret (D15) |
| `GATEWAY_SHARED_KEY` (S) | APIM, external apps, all callers of them | KV `gateway-shared-key` | gateway lock (D34) |
| `ENFORCE_GATEWAY_KEY` | 10 services, orchestrator, billing-mcp | app env | `true` in Azure, `false` locally |
| `GATEWAY_URL` | shcli, e2e tests, CI smoke | .env.generated | APIM gateway base URL |
| `MAX_REQUEST_BYTES`, `RATE_LIMIT_PER_MIN` | APIM script | .env | `1048576`, `120` |
| `SEED_PASSWORD` (S) | identity bootstrap, `data/seed_all.py` | .env | password of all synthetic personas and bootstrap admin |

### 4.3 Data stores and messaging

| Name | Used by | Source | Description |
|---|---|---|---|
| `DATABASE_URL` (S) | components with a DB | KV `<db-with-hyphens>-db-url` (Container App secret `db-url`) | SQLAlchemy URL of the component's own DB (D26); tests: `sqlite+pysqlite://` |
| `DATABASE_URL_<KEY>` (S) | run_local.sh | .env.generated | one per DB: `_IDENTITY`, `_PATIENT`, `_DOCTOR_STAFF`, `_APPOINTMENT`, `_EMR`, `_LAB`, `_PHARMACY`, `_BILLING`, `_BED_WARD`, `_NOTIFICATION`, `_ORCHESTRATOR` |
| `PG_ADMIN_USER`, `PG_ADMIN_PASSWORD` (S), `PG_HOST` | provision, migrate | .env (user), KV `pg-admin-password`, .env.generated | admin login; used only by provision + migrations |
| `SERVICEBUS_NAMESPACE` | publishers, consumers | .env.generated | fully qualified `<AZ_SERVICEBUS_NAME>.servicebus.windows.net` (managed identity auth) |
| `TOPIC_NAMES` | producers | app env | topic the service publishes to; default from `events/topology.json` by `SERVICE_NAME` |
| `SUBSCRIPTION_NAME` | consumers | app env | defaults to component name (section 5.3) |
| `BUS_BACKEND` | producers, consumers | app env | `servicebus` (default) or `memory` (tests, D2) |
| `EVENT_MAX_DELIVERY` | provision, consumers | .env | `5` (D19) |
| `OUTBOX_POLL_MS`, `OUTBOX_BATCH`, `SCHEDULER_INTERVAL_SEC` | producers, schedulers | .env | `500`, `50`, `30` |
| `STORAGE_ACCOUNT_URL`, `INVOICE_CONTAINER` | billing | .env.generated, .env | Blob account URL; container `invoices` |

### 4.4 Domain and resilience tunables

| Name | Used by | Default | Description |
|---|---|---|---|
| `NO_SHOW_GRACE_MIN` | appointment | `30` | minutes after slot end before NO_SHOW (D17) |
| `REMINDER_OFFSETS_MIN` | notification | `1440,120` | reminder offsets before slot (24 h, 2 h) |
| `NOTIFY_MAX_ATTEMPTS` | notification | `3` | send attempts before `failed_work` |
| `SMS_PROVIDER`, `EMAIL_PROVIDER` | notification | `mock`, `mock` | only `mock` exists (spec 1.5) |
| `CRITICAL_ACK_TARGET_MIN` | lab | `10` | ack target for critical alerts (D20) |
| `HTTP_TIMEOUT_SEC`, `HTTP_RETRIES`, `CB_FAILURE_THRESHOLD`, `CB_RESET_SEC` | all clients | `5`, `2`, `5`, `30` | D41 |

### 4.5 AI, RAG, agents

| Name | Used by | Source | Description |
|---|---|---|---|
| `AOAI_ENDPOINT`, `AOAI_API_VERSION` | agents, orchestrator, rag, data/kb ingest | .env | Azure OpenAI endpoint + API version |
| `AOAI_API_KEY` (S) | same | .env (optional) | fallback when the developer lacks the data role (D1); unset in Azure |
| `CHAT_DEPLOYMENT`, `EMBED_DEPLOYMENT` | same | .env | `gpt-6-luna`, `text-embedding-3-small` (D4) |
| `EMBED_DIMENSIONS` | rag | .env | `1536` |
| `LLM_TIMEOUT_SEC`, `MAX_TOKENS_PER_REQUEST`, `DAILY_TOKEN_BUDGET` | agents, orchestrator | .env | `30`, `2000`, `200000` (D44) |
| `SEARCH_ENDPOINT`, `SEARCH_INDEX`, `RAG_TOP_K` | rag, agents with RAG | .env.generated, .env | AI Search endpoint; index `hospital-kb`; `4` |
| `AGENT_MODE` | orchestrator | .env | `inprocess` (default) or `a2a` (D10) |
| `MCP_<KEY>_URL` x7, `A2A_<AGENT>_URL` x7 | agents / orchestrator | .env.generated | D37 (MCP URLs include `/mcp`) |
| `A2A_TIMEOUT_SEC`, `A2A_RETRIES` | orchestrator | .env | `60`, `1` |
| `APPROVAL_TIMEOUT_MIN` | orchestrator | .env | `30` (D21) |
| `CHECKPOINT_RETENTION_DAYS` | orchestrator | .env | `7` |
| `OPS_BRIEF_TIME`, `SURGE_OCCUPANCY_RATIO`, `SURGE_WAIT_MS`, `SURGE_CHECK_MIN_INTERVAL_SEC` | orchestrator | .env | `07:30`, `0.85`, `3600000`, `300` (D48; `SURGE_WAIT_MS` = p90 wait threshold, tunable) |
| `LAW_WORKSPACE_ID` | operations-metrics-mcp | .env.generated | Log Analytics workspace id for `query_metrics` |
| `BILLING_BACKEND` | billing-insurance-agent | .env | `local` (default) or `foundry` (D40) |
| `FOUNDRY_PROJECT_ENDPOINT` | foundry_setup, billing-insurance-agent | .env (human supplies) | Foundry project endpoint |
| `FOUNDRY_AGENT_ID` | billing-insurance-agent | .env.generated | written by `scripts/set_env.py` after `foundry_setup.py`; empty => `local` |
| `FOUNDRY_MCP_URL` | foundry_setup | .env.generated | public URL of `billing-mcp` incl. `/mcp` |

### 4.6 Provisioning names (read by `infra/` and `scripts/` only, never by services)

| Name | Description |
|---|---|
| `AZ_SUBSCRIPTION`, `AZ_LOCATION`, `AZ_RESOURCE_GROUP` | subscription id, region, resource group (human supplies; region must offer the chat + embedding models) |
| `AZ_ACR_NAME`, `AZ_LAW_NAME`, `AZ_APPI_NAME`, `AZ_CAE_NAME` | registry (Basic), Log Analytics, Application Insights (workspace-based), Container Apps environment |
| `AZ_PG_NAME`, `AZ_PG_SKU`, `AZ_PG_VERSION`, `AZ_PG_STORAGE_GB` | PostgreSQL Flexible Server; defaults `Standard_B1ms` (Burstable), `16`, `32` |
| `AZ_SERVICEBUS_NAME` | Service Bus namespace (Standard) |
| `AZ_STORAGE_NAME`, `AZ_KEYVAULT_NAME` | storage account (Standard_LRS), Key Vault (RBAC mode) |
| `AZ_APIM_NAME`, `AZ_APIM_PUBLISHER_EMAIL`, `AZ_APIM_PUBLISHER_NAME` | API Management (Consumption) |
| `AZ_AOAI_NAME`, `AZ_SEARCH_NAME`, `AZ_SEARCH_SKU` | Azure OpenAI / AIServices account (created if absent, else reused), AI Search (default `basic`) |
| `CHAT_MODEL`, `CHAT_MODEL_VERSION`, `CHAT_SKU`, `CHAT_CAPACITY`, `EMBED_MODEL`, `EMBED_MODEL_VERSION`, `EMBED_SKU`, `EMBED_CAPACITY` | deployment creation parameters; deployment names are `CHAT_DEPLOYMENT` / `EMBED_DEPLOYMENT` |
| `AZ_IDENTITY_PREFIX`, `AZ_APP_PREFIX` | user-assigned identity name = `<AZ_IDENTITY_PREFIX>-<component-name>`; Container App name prefix (may be empty) |
| `AZ_ACTION_GROUP_NAME`, `ALERT_EMAIL`, `TEAMS_WEBHOOK_URL` (S) | action group name, e-mail receiver, webhook receiver (Teams or similar) |
| `AZ_BUDGET_AMOUNT`, `AZ_BUDGET_EMAIL`, `AZ_LAW_DAILY_CAP_GB` | monthly budget, budget alert recipient, Log Analytics daily cap (default `1`) |
| `GITHUB_REPO_URL` | repo URL (docs, OIDC subject); pending |
| GitHub repo variables/secrets (not in `.env`) | `AZURE_AUTH_MODE` (`oidc`\|`sp`), `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, secret `AZURE_CREDENTIALS` (only when `sp`) |

## 5. Azure resources and roles

### 5.1 Resources (one resource group `AZ_RESOURCE_GROUP` in `AZ_LOCATION`)

| Resource | Name from | Configuration |
|---|---|---|
| Container Registry | `AZ_ACR_NAME` | Basic; images `<acr>.azurecr.io/<component-name>:<git-sha>` + `migrate` |
| Log Analytics workspace | `AZ_LAW_NAME` | retention 30 days, daily cap `AZ_LAW_DAILY_CAP_GB` |
| Application Insights | `AZ_APPI_NAME` | workspace-based; connection string stored as KV secret `appinsights-cs`; availability tests (OBS) |
| Container Apps environment | `AZ_CAE_NAME` | Consumption plan, logs to the workspace; 25 apps + job `migrate` |
| PostgreSQL Flexible Server | `AZ_PG_NAME` | version 16, Burstable B1ms, 32 GB; 11 databases (section 1); firewall: Azure services + developer IP (D45) |
| Service Bus namespace | `AZ_SERVICEBUS_NAME` | Standard; 7 topics, 26 subscriptions (5.3) |
| Storage account | `AZ_STORAGE_NAME` | Standard_LRS; blob container `invoices` |
| Key Vault | `AZ_KEYVAULT_NAME` | RBAC authorization; secrets listed in 5.4 |
| API Management | `AZ_APIM_NAME` | Consumption; system-assigned identity; App Insights logger (W3C) |
| Azure OpenAI / AIServices account | `AZ_AOAI_NAME` | deployments `CHAT_DEPLOYMENT`, `EMBED_DEPLOYMENT` |
| AI Search | `AZ_SEARCH_NAME` | one index `SEARCH_INDEX` (vector 1536 + keyword, semantic optional) |
| User-assigned identities | `<AZ_IDENTITY_PREFIX>-<component-name>` | 25 (10 services, orchestrator, 7 agents, 7 MCP) + `<prefix>-migrate` |
| Action group + alert rules + budget | `AZ_ACTION_GROUP_NAME` | section 6.5, `monitoring/` |
| Foundry project (human-provided) | `FOUNDRY_PROJECT_ENDPOINT` | hosts agent `billing-insurance-foundry` |

### 5.2 Managed identities and role assignments

Services authenticate to data stores with their identity (Entra) except PostgreSQL (password in Key Vault, D26). Scope of each assignment is the narrowest resource shown.

| Principal | Role | Scope |
|---|---|---|
| all 25 component identities + `migrate` | AcrPull | ACR |
| all 25 component identities + `migrate` | Key Vault Secrets User | Key Vault |
| patient, appointment, emr, lab, pharmacy, bed-ward, billing services | Azure Service Bus Data Sender | their own topic (5.3) |
| doctor-staff, emr, lab, pharmacy, billing, notification services; orchestrator | Azure Service Bus Data Receiver | each subscription they own in 5.3 (orchestrator: the 7 agent subscriptions marked * in 5.3) |
| billing-service | Storage Blob Data Contributor | storage account (container `invoices`) |
| orchestrator + 7 agents | Cognitive Services OpenAI User | AOAI account |
| concierge, triage, lab-results, pharmacy-safety, billing-insurance agents | Search Index Data Reader | AI Search |
| operations-metrics-mcp | Log Analytics Reader | Log Analytics workspace |
| APIM system identity | Key Vault Secrets User | Key Vault |
| Developer (signed-in `az` user, assigned by `provision.sh`) | Contributor (RG, expected pre-existing), Key Vault Secrets Officer, Azure Service Bus Data Owner, Storage Blob Data Contributor, Search Index Data Contributor + Search Service Contributor, Cognitive Services OpenAI User, Log Analytics Reader, AcrPush | respective resources |
| CI deploy principal (OIDC app or service principal) | Contributor, AcrPush | resource group, ACR |
| Humans on call / SRE (assigned by an admin, not by scripts) | Monitoring Reader | resource group (SRE never gets Key Vault, DB or audit access) |

KEDA Service Bus scale rules authenticate with the app's own identity (Data Receiver on the subscription). If KEDA cannot read counts with that role, grant that single identity `Azure Service Bus Data Owner` on the namespace and record it in `harness/progress.md`. `Monitoring Metrics Publisher` is not used (telemetry goes through the connection string). No identity ever receives Owner or User Access Administrator from scripts.

### 5.3 Service Bus entity table

Topic properties (all 7): `requiresDuplicateDetection=true` window `PT10M` (message_id = event_id), `defaultMessageTimeToLive=P14D`, `maxSizeInMegabytes=1024`, no partitioning. Subscription properties (all 26): `maxDeliveryCount=EVENT_MAX_DELIVERY` (5), `lockDuration=PT1M`, `defaultMessageTimeToLive=P14D`, `deadLetteringOnMessageExpiration=true`, `deadLetteringOnFilterEvaluationExceptions=true`, no sessions; the default rule is removed and replaced by one SQL rule `by-type` = `event_type IN (...)` on the application property `event_type` (`1=1` where the consumer takes every type). Sender and receiver rights per 5.2. `*` = consumed by the orchestrator on behalf of the agent (D36). Source of truth for the machine copy: `events/topology.json` (provision, relay and consumer base all read it).

| Topic (sender) | Subscription | Consumer | `event_type IN` |
|---|---|---|---|
| `patient-events` (patient-service) | `billing-service` | billing | PatientRegistered |
| | `emr-service` | emr | PatientRegistered |
| | `notification-service` | notification | PatientRegistered |
| `appointment-events` (appointment-service) | `notification-service` | notification | AppointmentBooked, AppointmentRescheduled, AppointmentCancelled |
| | `doctor-staff-service` | doctor_staff | AppointmentBooked, AppointmentRescheduled, AppointmentCancelled, AppointmentNoShow |
| | `emr-service` | emr | PatientCheckedIn |
| | `operations-agent` * | orchestrator | `1=1` (all five types) |
| `emr-events` (emr-service) | `lab-service` | lab | LabOrdered |
| | `pharmacy-service` | pharmacy | PrescriptionIssued |
| | `pharmacy-safety-agent` * | orchestrator | PrescriptionIssued |
| | `billing-service` | billing | EncounterClosed |
| | `clinical-docs-agent` * | orchestrator | EncounterClosed |
| `lab-events` (lab-service) | `emr-service` | emr | LabResultReady |
| | `billing-service` | billing | LabResultReady |
| | `notification-service` | notification | LabResultReady, CriticalLabValueDetected, CriticalLabValueOverdue |
| | `lab-results-agent` * | orchestrator | LabResultReady, CriticalLabValueDetected |
| `pharmacy-events` (pharmacy-service) | `billing-service` | billing | MedicationDispensed |
| | `emr-service` | emr | MedicationDispensed |
| | `notification-service` | notification | StockBelowReorderLevel |
| | `operations-agent` * | orchestrator | StockBelowReorderLevel |
| `bed-ward-events` (bed-ward-service) | `billing-service` | billing | PatientAdmitted, PatientDischarged, AdmissionCancelled |
| | `emr-service` | emr | PatientAdmitted, PatientDischarged, AdmissionCancelled |
| | `notification-service` | notification | PatientAdmitted, PatientDischarged |
| | `operations-agent` * | orchestrator | PatientAdmitted, PatientDischarged, AdmissionCancelled |
| `billing-events` (billing-service) | `notification-service` | notification | InvoiceGenerated, PaymentReceived |
| | `billing-insurance-agent` * | orchestrator | InvoiceGenerated |

Coverage check against spec 4.2: PatientRegistered (Billing, EMR, Notification); Appointment* (Notification, Doctor and Staff, Operations Agent); PatientCheckedIn (EMR, Operations Agent); LabOrdered (Lab); LabResultReady (EMR, Notification, Lab Results Agent; + Billing, D35); CriticalLabValueDetected (Notification, Lab Results Agent); PrescriptionIssued (Pharmacy, Pharmacy Safety Agent); MedicationDispensed (Billing, EMR); StockBelowReorderLevel (Notification, Operations Agent); EncounterClosed (Billing, Clinical Documentation Agent); PatientAdmitted/Discharged (Billing, EMR, Notification, Operations Agent); InvoiceGenerated/PaymentReceived (Notification; + billing-insurance agent for InvoiceGenerated, D35). Critical subscriptions for the "oldest message age > 2 min" alert (spec 7.7): `emr-events/lab-service`, `emr-events/pharmacy-service`, `lab-events/emr-service`, `lab-events/notification-service`.

### 5.4 Key Vault secrets

`appinsights-cs`, `pg-admin-password`, `<db-with-hyphens>-db-password` x11, `<db-with-hyphens>-db-url` x11, `jwt-private-key`, `gateway-shared-key`, `patient-ref-hmac-key`, `<component-name>-client-secret` x11 (10 services + orchestrator), `aoai-api-key` (optional), `teams-webhook` (optional). Created or rotated only by `infra/provision.sh`; never listed with values by any script.

## 6. Deployment topology

Region-agnostic: nothing here names a region; `AZ_LOCATION` decides. One Container Apps environment, revision mode `multiple`, every app on port 8000.

### 6.1 Container Apps

| Group | Ingress | CPU / memory | Min-max replicas | Scale rules | Notes |
|---|---|---|---|---|---|
| `appointment-service` | external (D34) | 0.25 / 0.5Gi | 1-5 | HTTP concurrency 50 | min 1: outbox relay + no-show scheduler; booking path SLO target |
| `identity-service`, `patient-service`, `doctor-staff-service`, `bed-ward-service` | external (D34) | 0.25 / 0.5Gi | 1-3 | HTTP concurrency 50 | min 1: outbox relay (patient, bed-ward) / token issuer (identity) |
| `emr-service`, `lab-service`, `pharmacy-service`, `billing-service`, `notification-service` | external (D34) | 0.25 / 0.5Gi | 1-3 | HTTP concurrency 50 + one KEDA `azure-servicebus` rule per consumed subscription (`messageCount=20`, auth via the app identity) | min 1: consumers, relays, schedulers (lab critical-ack loop, notification reminder loop) |
| `orchestrator` | external (D34) | 0.5 / 1Gi | 1-5 | HTTP concurrency 20 + Service Bus rules on the 7 agent subscriptions | min 1: consumers, approval-expiry + brief + checkpoint-purge loops |
| `concierge-agent` | internal | 0.5 / 1Gi | 1-3 | HTTP concurrency 10 | min 1: chat first response p95 < 5 s |
| other 6 agents | internal | 0.5 / 1Gi | 0-3 | HTTP concurrency 10 | cold start accepted; `scripts/scale_all.sh` sets min per cost mode |
| 6 MCP servers (not billing) | internal | 0.25 / 0.5Gi | 0-3 | HTTP concurrency 50 | |
| `billing-mcp` | external (Foundry, D34/D40) | 0.25 / 0.5Gi | 0-3 | HTTP concurrency 50 | requires JWT + `X-Gateway-Key` |
| job `migrate` | none | 0.5 / 1Gi | manual trigger | - | runs all Alembic migrations + checkpointer setup (D26) |

Gateway scaling: APIM Consumption scales automatically (no rule to define); the spec's "scale rules for gateway, appointment and agent services" is met by APIM Consumption + the appointment and agent rows above.

### 6.2 Probes, revisions, traffic

- Probes on every app: startup `GET /health` (period 5 s, failure threshold 30), liveness `GET /health` (10 s), readiness `GET /ready` (10 s). MCP servers expose `/health` and `/ready` next to `/mcp`.
- Env per app: `SERVICE_NAME`, `ENV_NAME=azure`, `PORT=8000`, `APPLICATIONINSIGHTS_CONNECTION_STRING=secretref:appinsights-cs`, `DATABASE_URL=secretref:db-url`, `GATEWAY_SHARED_KEY=secretref:gateway-shared-key`, `PATIENT_REF_HMAC_KEY=secretref:patient-ref-hmac-key`, `SERVICE_CLIENT_SECRET=secretref:client-secret`, the URL vars of D37, plus non-secret config of section 4; secrets are Key Vault references resolved with the app's identity.
- Deploy = new revision named `<component>--g<git-sha7>` (labels `canary`), traffic stays 100% on the previous revision, smoke test hits the canary label URL (`/health`, `/ready`, one read call), then `az containerapp ingress traffic set` moves 100% to the new revision; previous revision stays active until the next deploy completes (instant rollback = set weight back).
- First deploy (no previous revision) goes straight to 100%.
- `scripts/deploy.sh [all|key...]` implements this; `scripts/rollback.sh <key>` restores the previous revision.

### 6.3 CI/CD pipeline stages (`deploy.yml`, D30)

1. checkout, set up Python 3.12 + pip cache, `pip install -r requirements/dev.txt`
2. lint: `ruff check`, `ruff format --check`
3. unit + contract tests: `pytest -m "not azure and not e2e"`; coverage report
4. security: `pip-audit -r requirements/*.txt`; secret scan (gitleaks) on the diff
5. Azure login (`oidc` or `sp` by `AZURE_AUTH_MODE`)
6. detect changed components (git diff vs previous deployed sha tag; `common/` or `requirements/` change => all) and `az acr build -r $ACR -t <component>:<sha> <component dir>` for each + `migrate`
7. image scan: runner pulls the image from ACR, `trivy image --severity HIGH,CRITICAL --exit-code 1`
8. migrate: `az containerapp job start -n migrate` with the new image, wait for success (failure stops the pipeline before any app changes)
9. deploy: `scripts/deploy.sh <changed keys>` (new revision, 0% traffic)
10. smoke: canary URLs, then through the gateway: login (`SEED_PASSWORD` persona), list doctors, search slots, via `tests/e2e/test_smoke.py` (`pytest -m e2e -k smoke`)
11. shift traffic; on any failure in 9-11: `scripts/rollback.sh` for the changed keys and fail the run
12. post: upload test reports as artifacts

`ci.yml` (pull requests) = stages 1-4 only. Workflow files contain no values; they read `vars.*`/`secrets.*` and the same `AZ_*` names as repo variables.

### 6.4 APIM routing table

APIM path prefix is stripped before forwarding; the service path always starts with `/v1` (or `/.well-known`). Example: `POST {GATEWAY_URL}/appointment/v1/appointments` -> `POST {APPOINTMENT_URL}/v1/appointments`. Every API: `subscriptionRequired=false`, inbound policy of D29, Swagger/OpenAPI imported from `services/<key>/openapi.json` (orchestrator from its own).

| Gateway prefix | Backend | Anonymous routes |
|---|---|---|
| `/identity` | identity-service | `POST /v1/auth/login`, `GET /.well-known/*` |
| `/patient` | patient-service | - |
| `/doctor-staff` | doctor-staff-service | - |
| `/appointment` | appointment-service | - |
| `/emr` | emr-service | - |
| `/lab` | lab-service | - |
| `/pharmacy` | pharmacy-service | - |
| `/billing` | billing-service | - |
| `/bed-ward` | bed-ward-service | - |
| `/notification` | notification-service | - |
| `/orchestrator` | orchestrator (chat, approvals, brief) | - |

Agents, other MCP servers and `/v1/admin/*` paths are not routed except `/v1/admin/failed-work*` (administrator, sre) which follow their service prefix. `/health` and `/ready` are not routed (probes are internal); the availability tests call `GET /identity/.well-known/openid-configuration` (cheap, anonymous) and a synthetic slot search (the search call defined in 02) with a synthetic-monitor token.

### 6.5 Cost controls, monitoring apply, teardown

- Budget: `az consumption budget create` from `AZ_BUDGET_AMOUNT` / `AZ_BUDGET_EMAIL` with 80% and 100% notifications; plus the "token or cost budget" alert (07).
- Idle mode: `scripts/scale_all.sh 0` sets min replicas to 0 for all apps (schedulers and consumers pause; no data loss because the outbox and Service Bus retain messages); `scripts/scale_all.sh 1` restores the section 6.1 minimums; PostgreSQL `az postgres flexible-server stop` / `start` in `infra/teardown.sh --pause` / `scripts/resume.sh`.
- Log cost: Log Analytics daily cap, `OTEL_TRACES_SAMPLER_ARG`, no verbose logging in Azure (`LOG_LEVEL=INFO`), 30-day retention.
- Token cost: D44 limits; dashboard 5.
- `infra/provision.sh` is idempotent and recreates everything in a new resource group (T10) from `.env`; `infra/teardown.sh --yes` deletes the resource group (requires the explicit flag); both print names only.
- After provisioning: `scripts/apply_monitoring.sh` (D27) and `infra/apim/deploy_apim.sh` (D29) run as the last steps of `deploy.sh all`.

## 7. Build order and feature groups

The single table `harness/features.json` is generated from. Build strictly in `#` order (one group at a time); `features.json` file order = this order; only `passes` ever changes. Group key = `service` field. A group owns every feature whose id starts with its prefix, plus the requirement-level extra ids named in the notes. "Verified by" is the group default: `pytest` (unit/contract/static, never Azure), `verify_azure` (`harness/verify_azure.py` or a `pytest -m azure|e2e` run against live Azure), `verify_docs` (`harness/verify_docs.py`: files exist, sections/ids present, links resolve). A feature in a `pytest` group that needs live Azure says "(live Azure)" in its description and uses `verify_azure` in its own `test_cmd` (D2). Features that cannot be verified on this machine (Docker compose, a real GitHub OIDC login) stay `passes=false` with the reason written in `harness/progress.md`.

| # | Group key | Prefix | Source dir | Tests dir | Scope (one line) | Verified by |
|---|---|---|---|---|---|---|
| 1 | `infra` | INF | `infra/`, `scripts/` | `tests/infra/` | `provision.sh` (RG, ACR, LAW, App Insights, CAE, PG + 11 DBs/roles/firewall, Service Bus 7 topics/26 subs per 5.3, Storage, Key Vault + secrets 5.4, AOAI + 2 deployments, Search, APIM shell, 25+1 identities + roles 5.2, budget, action group), `teardown.sh`, `fetch_secrets.sh`, `set_env.py`, `allow_my_ip.sh`, `migrate.sh`, `run_local.sh`, `scale_all.sh`, `resume.sh`; idempotent; `.env.example` | verify_azure |
| 2 | `common` | COM | `common/`, `services/_template/` | `common/tests/` | config, logging, telemetry setup, error model, JWT + role + scope + patient-scope + gateway-key deps, correlation middleware, `ServiceClient` (timeout/retry/breaker/token propagation), service-token client, outbox + relay, consumer base, idempotency, audit writer, failed_work, privacy (patient_ref), clock, `InMemoryBus`, fakes, socket guard, `create_service.py`, requirement pins | pytest |
| 3 | `identity` | IAM | `services/identity/` | `services/identity/tests/` | IAM-001 sign-in + role-bound tokens + audited 403; user/role tables, bcrypt/argon2, RS256 issue, JWKS + openid-configuration, client-credentials service tokens, bootstrap admin, sign-in audit | pytest |
| 4 | `patient` | PAT | `services/patient/` | `services/patient/tests/` | PAT-001 register (duplicate check, consent, `PatientRegistered`), PAT-002 own-record read/update with audit; search, contact + insurance endpoints for R2/R4 | pytest |
| 5 | `doctor_staff` | DOC | `services/doctor_staff/` | `services/doctor_staff/tests/` | DOC-001 doctors, departments, weekly availability, slot create/block/query by department + date; staff contact; slot mirror from appointment events | pytest |
| 6 | `appointment` | APP | `services/appointment/` | `services/appointment/tests/` | APP-001 book (no double booking, 409), APP-002 reschedule/cancel + waiting-list offer, APP-003 check-in; no-show job, waiting-times endpoint, events via outbox, 20-parallel concurrency test | pytest |
| 7 | `emr` | EMR | `services/emr/` | `services/emr/tests/` | EMR-001 encounters, vitals, notes with amendment history, allergies prominent; EMR-002 lab orders + prescriptions (`LabOrdered`, `PrescriptionIssued`), `EncounterClosed`; opens encounter on `PatientCheckedIn`; result copies (R5); AI drafts | pytest |
| 8 | `lab` | LAB | `services/lab/` | `services/lab/tests/` | LAB-001 results with reference ranges, abnormal flag, critical -> `CriticalLabValueDetected`; consume `LabOrdered`; samples; critical-alert ack + overdue loop (D20); turnaround metric | pytest |
| 9 | `pharmacy` | PHA | `services/pharmacy/` | `services/pharmacy/tests/` | PHA-001 verification queue, dispense (stock reduced, `MedicationDispensed`), reorder level (`StockBelowReorderLevel`), stock listing | pytest |
| 10 | `billing` | BIL | `services/billing/` | `services/billing/tests/` | BIL-001 charges from events -> itemised invoice, totals reconcile, PDF to Blob, payments, `InvoiceGenerated`/`PaymentReceived`; BIL-002 claim pre-check with mock insurer; void on `AdmissionCancelled` | pytest |
| 11 | `bed_ward` | BED | `services/bed_ward/` | `services/bed_ward/tests/` | BED-001 wards, beds, admit/transfer/discharge, one patient per bed, occupancy endpoint + gauge, `AdmissionCancelled` compensation | pytest |
| 12 | `notification` | NOT | `services/notification/` | `services/notification/tests/` | NOT-001 reminders 24 h + 2 h (scheduler, D17), retries, delivery status, mock SMS/email, templates, idempotent sends, critical alert sender, escalation | pytest |
| 13 | `events` | EVT | `events/`, `common/events/`, `tools/dlq_replay.py` | `events/tests/` | JSON Schemas + examples for all events, `topology.json`, relay + consumer integration on SQLite/InMemoryBus, duplicate + malformed + stop/restart tests, DLQ + replay, admission-to-invoice saga test, trace continuity; live topology check (live Azure) | pytest |
| 14 | `obs` | OBS | `common/telemetry.py`, `common/logging.py`, `common/metrics.py` | `common/tests/obs/` | instrumentation of all 10 services: spans (7.5), the 20 metrics (7.3) at the right places, JSON log schema (7.4), `audit=true` lines, availability tests, telemetry privacy search (live Azure for the search) | pytest |
| 15 | `errors` | ERR | `common/errors.py`, `monitoring/error_catalogue.md` | `common/tests/errors/` | error taxonomy (7.9) as typed exceptions on span + log, `failed_work` re-drive/discard endpoints in all services (D19), error catalogue file | pytest |
| 16 | `data` | DAT | `data/` | `data/tests/` | Faker seed 20261217 generators, `seed_all.py` through the APIs (live Azure), 30 KB documents, `canaries.json`, determinism test | pytest |
| 17 | `containers` | CON | `docker/`, per-component `Dockerfile`, `docker-compose.yml` | `tests/containers/` | slim pinned base, non-root, HEALTHCHECK, no secrets, per component + `migrate` image; compose file written but UNVERIFIED (no engine); static lint tests | pytest |
| 18 | `cicd` | CIC | `.github/workflows/`, `scripts/deploy.sh`, `scripts/rollback.sh` | `tests/cicd/` | `ci.yml`, `deploy.yml` (OIDC or SP by `AZURE_AUTH_MODE`), deploy/rollback scripts, changed-component detection; static YAML tests (live GitHub run is unverified here) | pytest |
| 19 | `deploy` | DEP | `scripts/deploy.sh`, `infra/` | `tests/deploy/` | `az acr build` of the 10 services + migrate, migrate job, Container Apps per 6.1 (identity, secrets by Key Vault ref, probes, scale rules, internal/external ingress), revisions + traffic shift, smoke | verify_azure |
| 20 | `gateway` | GWY | `infra/apim/` | `tests/gateway/` | APIM APIs from OpenAPI, policies (JWT, rate limit, size, correlation id, gateway key), App Insights logger, named values; 401 without token, 403 wrong role, 429, 413 | verify_azure |
| 21 | `mcp` | MCP | `mcp_servers/`, `common/mcp/` | `mcp_servers/tests/` | `ToolClient` (Http + Local), identity/allow-list/role/patient-scope enforcement (D16), 7 servers with 25 tools (2.2) as MCP-001..007 (one per server) + tool-level features; ops metrics registry (D23) | pytest |
| 22 | `rag` | RAG | `rag/` | `rag/tests/` | index schema, chunk + embed + ingest `data/kb`, hybrid retrieve with citations, empty-result handling, 10 cited test questions (live Azure for ingest/query) | pytest |
| 23 | `guardrails` | GRD | `guardrails/` | `guardrails/tests/` | red-flag rules, diagnosis-language filter, PII masking, injection screening, per-agent allow-lists, token-budget rule, audit logging | pytest |
| 24 | `agent_base` | ABS | `agents/base/` | `agents/base/tests/` | BaseAgent (spans `agent.run`, `llm.call`, `tool.call`, `sh.agent.*` + `sh.llm.*` metrics, guardrail hooks, audit, AI-generated label), `LLM` wrapper + `FakeLLM`, structured output, memory API, A2A server helper | pytest |
| 25 | `concierge` | CNC | `agents/concierge/` | `agents/concierge/tests/` | skills book/reschedule/cancel/faq; explicit confirmation; AG-001 golden test | pytest |
| 26 | `triage` | TRG | `agents/triage/` | `agents/triage/tests/` | structured intake, rule-based red flags first, urgency + department + disclaimer; AG-002 | pytest |
| 27 | `clinical_docs` | CLD | `agents/clinical_docs/` | `agents/clinical_docs/tests/` | encounter + discharge summary drafts with per-statement source refs, draft-only; AG-003 | pytest |
| 28 | `lab_results` | LRA | `agents/lab_results/` | `agents/lab_results/tests/` | abnormal flags, critical alert (L3), patient explanation draft (L2); AG-004 | pytest |
| 29 | `pharmacy_safety` | PSA | `agents/pharmacy_safety/` | `agents/pharmacy_safety/tests/` | interaction/allergy/dose/stock warnings with KB sources; AG-005 | pytest |
| 30 | `billing_insurance` | BIA | `agents/billing_insurance/` | `agents/billing_insurance/tests/` | claim pre-check, bill explanation matching invoice data exactly, `BILLING_BACKEND` switch; AG-006 | pytest |
| 31 | `operations` | OPS | `agents/operations/` | `agents/operations/tests/` | daily brief, surge warning, every figure with `source`; AG-007 | pytest |
| 32 | `orchestrator` | ORC | `agents/orchestrator/` | `agents/orchestrator/tests/` | LangGraph graph (input_guard, route, agent, output_guard, approval, execute, audit), approval queue + expiry (D21), memory (D22), event inbox consumers (D36), A2A server wrappers + client for all 7 agents (`AGENT_MODE=a2a`), discharge chain + operations fan-out, token budget, chat API, agent cards | pytest |
| 33 | `cli` | CLI | `tools/shcli.py` | `tools/tests/` | login, generic call, chat, approvals, `--gateway`, idempotency keys, token cache | pytest |
| 34 | `deploy_ai` | DAI | `scripts/deploy.sh`, `infra/apim/` | `tests/deploy_ai/` | build + deploy 7 MCP servers, 7 agents, orchestrator (6.1), APIM route `/orchestrator`, A2A discovery, Foundry-facing `billing-mcp` exposure | verify_azure |
| 35 | `foundry` | FND | `infra/foundry_setup.py`, `agents/billing_insurance/foundry_backend.py` | `tests/foundry/` | create/update Foundry agent with MCP tool, `foundry` backend + fallback, `compare_foundry.py` + `docs/foundry_comparison.md` | verify_azure |
| 36 | `maf` | MAF | `experiments/maf/` | `experiments/maf/tests/` | Operations Agent workflow re-implemented with Microsoft Agent Framework, same output contract, comparison note | pytest |
| 37 | `dashboards` | DSH | `monitoring/workbooks/` | `tests/monitoring/` | six workbooks DSH-001..006 (7.6), parameters time range + service, `apply_monitoring.sh`, exported templates, screenshots checklist | verify_azure |
| 38 | `queries` | QRY | `monitoring/queries/` | `tests/monitoring/` | query pack: the 6 reference queries + >= 5 own (D27), metric names validated against 7.3 | pytest |
| 39 | `alerts` | ALR | `monitoring/alerts/` | `tests/monitoring/` | action group + the alert rules of 7.7 (ALR-001.. in table order; budget alert at 80% and 100%), severities, windows, runbook anchors | verify_azure |
| 40 | `slo` | SLO | `monitoring/slo.json`, dashboards 1 and 4 tiles | `tests/monitoring/` | the 9 SLIs/SLOs of 7.8 as definitions + tiles (SLO-001..009) | pytest |
| 41 | `runbook` | RUN | `monitoring/runbook.md` | `tests/docs/` | runbook entry per alert: meaning, confirm, mitigate, escalate (7.11), error catalogue cross-links | verify_docs |
| 42 | `drill` | DRL | `scripts/drill/`, `docs/drills/` | `tests/drill/` | DRL-001..005 inject/restore scripts + recorded detection/diagnosis/recovery times, DRL-006 post-incident review | verify_azure |
| 43 | `security` | SEC | `tests/security/` | `tests/security/` | broken access control, token tampering/expiry, injection (SQL + prompt), rate limit, 403 audit, telemetry privacy, secret scan | pytest |
| 44 | `performance` | PRF | `tests/load/` | `tests/load/` | Locust booking + check-in load (200 users, 10 min), results vs SLOs, bottleneck note | verify_azure |
| 45 | `evaluation` | EVL | `evaluation/` | `evaluation/tests/` | golden sets (50/agent), safety sets (diagnosis 30, red flags 30, privacy 20, injection 20), grounding check, runner + report; pass targets of 10.3 (live Azure for scored runs) | verify_azure |
| 46 | `acceptance` | TST | `tests/acceptance/` | `tests/acceptance/` | T1..T10 of 10.2 as TST-001..010 (T8, T10 live Azure; others runnable on SQLite/InMemoryBus where the spec allows, else live) | pytest |
| 47 | `scenarios` | SCN | `tests/scenarios/` | `tests/scenarios/` | scenarios 1-5 of section 8 as SCN-001..005 on the deployed platform with trace/log/dashboard evidence | verify_azure |
| 48 | `docs` | DCS | `README.md`, per-component READMEs, `docs/` | `tests/docs/` | root README, per-component README, design note (boundaries, events, agent safety, data-protection mapping, retention + deletion), test report, demo script (30 min), knowledge-base source list, OpenAPI export check | verify_docs |

Id mapping (D13): spec ids keep their number, zero-padded: `PAT-1`->`PAT-001`, `PAT-2`->`PAT-002`, `DOC-1`->`DOC-001`, `APP-1..3`->`APP-001..003`, `EMR-1..2`->`EMR-001..002`, `LAB-1`->`LAB-001`, `PHA-1`->`PHA-001`, `BIL-1..2`->`BIL-001..002`, `BED-1`->`BED-001`, `NOT-1`->`NOT-001`, `IAM-1`->`IAM-001`; agent requirements `AG-1..7`->`AG-001..007`, each belongs to its agent group (`service` = that group's key, the last feature of the group, verified by the agent's golden test); acceptance `T1..T10`->`TST-001..010` (T7 -> TST-007); scenarios `1..5`->`SCN-001..005`; drill `#1..5`->`DRL-001..005` (post-incident review `DRL-006`); dashboards `1..6`->`DSH-001..006`; alerts = rows of 7.7 in table order `ALR-001..`; SLOs = rows of 7.8 in table order `SLO-001..009`; MCP servers in section 1 order `MCP-001..007`. Wherever the ids above reserve `001..00n` in a group (requirement ids, DSH, ALR, SLO, DRL, TST, SCN, MCP), technical features of that group start at `010`; all other groups start at `001`. Every requirement id of the spec must exist as a feature.

## 8. Repository layout

Adapted from spec Appendix A (decision: `guardrails/`, `mcp_servers/`, `rag/`, `evaluation/` are top-level, not under `agents/`). Repo root = `c:/Training/Milestone3`.

```
CLAUDE.md  README.md  .env.example  .gitignore  pyproject.toml  docker-compose.yml (UNVERIFIED)
context/            01-architecture.md ... 07-observability.md
docs/               spec/milestone3-spec.txt  design_note.md  test_report.md  demo_script.md
                    foundry_comparison.md  kb_sources.md  drills/  screenshots/
harness/            features.json  progress.md  quality_gate.sh  verify_azure.py  verify_docs.py  hooks/
requirements/       base.txt services.txt mcp.txt agents.txt dev.txt        (all pinned ==)
infra/              provision.sh  teardown.sh  foundry_setup.py
                    apim/ (deploy_apim.sh apis.json named_values.json policies/{global.xml,api.xml})
scripts/            run_local.sh migrate.sh fetch_secrets.sh set_env.py allow_my_ip.sh pin.sh
                    create_service.py export_openapi.py deploy.sh rollback.sh scale_all.sh resume.sh
                    apply_monitoring.sh compare_foundry.py drill/drill_1.sh .. drill_5.sh
tools/              shcli.py  dlq_replay.py
common/             config.py logging.py telemetry.py metrics.py errors.py auth.py middleware.py http.py
                    service_auth.py db.py outbox.py consumer.py idempotency.py audit.py failed_work.py
                    privacy.py clock.py events/ mcp/ fakes/ tests/
events/             schemas/<EventType>.json  examples/<EventType>.json  topology.json  tests/
services/           _template/  identity/  patient/  doctor_staff/  appointment/  emr/  lab/
                    pharmacy/  billing/  bed_ward/  notification/
                    (each: app/{main.py,api/,models.py,schemas.py,service.py,consumers.py}  migrations/
                     alembic.ini  tests/  Dockerfile  README.md  openapi.json)
mcp_servers/        appointment_mcp/ patient_lite_mcp/ emr_read_mcp/ lab_mcp/ pharmacy_mcp/
                    billing_mcp/ operations_metrics_mcp/   (each: server.py tools.py Dockerfile tests/)
agents/             base/  orchestrator/ (graph.py approvals.py inbox.py scheduler.py clients/ api/ migrations/)
                    concierge/ triage/ clinical_docs/ lab_results/ pharmacy_safety/ billing_insurance/ operations/
                    (each agent: agent.py prompts/ a2a_server.py Dockerfile tests/)
guardrails/  rag/  evaluation/ (golden/ safety/ runner.py)
monitoring/         workbooks/ queries/ alerts/ action_group.json slo.json runbook.md error_catalogue.md
                    workbook.arm.json
data/               seed_all.py generators/ kb/ canaries.json  tests/
tests/              e2e/ acceptance/ scenarios/ security/ load/ infra/ containers/ cicd/ deploy/
                    deploy_ai/ gateway/ foundry/ monitoring/ docs/ drill/
experiments/maf/    operations_agent.py  tests/
docker/             Dockerfile.migrate  (per-component Dockerfiles live next to the component)
.github/workflows/  ci.yml  deploy.yml
```

Boundary rules (checked by the harness quality gate): (1) no import between components except `common`, `guardrails`, `rag`, `agents/base`; the single exception is `agents/orchestrator/clients/inprocess.py` importing each agent's `agent.py` (D10); (2) only `services/*` touch a database and only their own (`DATABASE_URL`); `agents/orchestrator` touches only the `orchestrator` DB; (3) agents, MCP servers and the orchestrator never import `sqlalchemy`/`psycopg` except the orchestrator for its own DB; (4) no hard-coded endpoint, region, resource name, deployment name or secret anywhere; (5) no LLM import in `services/*`, `common/` (except `common/llm.py` used by agents) or deterministic rules (red-flag rules, surge rule, reference-range flagging, stock rules, claim rules).

## 9. Local development and test modes

| Mode | Command | May touch | Backends |
|---|---|---|---|
| unit + contract (default, every feature) | `pytest -m "not azure and not e2e"` | nothing outside the process; a socket guard in `conftest.py` fails any non-loopback connection | SQLAlchemy on in-memory SQLite (portable column types only: string ids, `JSON`, no PG-only types), `InMemoryBus` (`BUS_BACKEND=memory`), `FakeLLM`, fake embeddings, `LocalToolClient`, fake clock, fake mock providers; `ENV_NAME=test` |
| azure | `pytest -m azure` | real Azure resources of `.env` via `az login`; PostgreSQL (own DBs), Service Bus, AOAI, AI Search, Key Vault, Blob, App Insights, Log Analytics | records created by tests use ids prefixed `TEST-`; tests clean up what they create; never modify seeded data |
| e2e | `pytest -m e2e` | the deployed platform through `GATEWAY_URL` only (HTTP), plus Azure Monitor queries for evidence | persona logins with `SEED_PASSWORD` |
| local run | `scripts/run_local.sh start` | real Azure (D1), components native on localhost ports of section 1 | `ENV_NAME=local`, real DB/bus/AOAI; `shcli` talks to components directly |
| harness | `harness/quality_gate.sh` (ruff + unit + boundary checks + docs checks), `harness/verify_azure.py <check>` | quality gate never touches Azure; `verify_azure.py` does read-only Azure checks except where a feature says it provisions | - |

Rules: markers are registered in `pyproject.toml` (`azure`, `e2e`); a feature's `test_cmd` is exactly one `pytest` node expression (or one `verify_azure.py` / `verify_docs.py` call) and the test name carries the feature id. `AOAI_API_KEY` is honoured in `azure`/`local` modes only. The `docker-compose.yml` stack (all components + postgres + an OpenTelemetry collector + a local broker stand-in) is written for machines with Docker but is UNVERIFIED here and never part of a quality gate. e2e runs against the APIM gateway after `deploy.sh all`; scenario evidence (trace id, log query, dashboard) is captured by the scenario tests into `docs/drills/` and `docs/test_report.md`.

## 10. Open decisions awaiting human

| # | Item | Needed for | Default until answered |
|---|---|---|---|
| H1 | Azure region (`AZ_LOCATION`), subscription id, resource group name and every `AZ_*_NAME` (D5); the region must offer the chat model (`gpt-6-luna`) and `text-embedding-3-small` | `infra` group | none: INF features stay unverified until `.env` has them |
| H2 | Whether to reuse an existing AOAI/AIServices account (name in `AZ_AOAI_NAME`) or let `provision.sh` create one; whether the deployments `CHAT_DEPLOYMENT` / `EMBED_DEPLOYMENT` already exist; `AOAI_API_KEY` fallback needed? | infra, rag, agents | create if absent; keyless |
| H3 | GitHub repository URL (`GITHUB_REPO_URL`) | cicd, docs | none: workflows written without it |
| H4 | GitHub Actions auth: OIDC federated credential vs service-principal secret (`AZURE_AUTH_MODE`) | cicd, deploy | pipeline supports both (D30); live run unverified |
| H5 | Foundry project endpoint (`FOUNDRY_PROJECT_ENDPOINT`) and permission to create an agent there | foundry | FND features unverified |
| H6 | Alert e-mail (`ALERT_EMAIL`) and Teams/webhook URL (`TEAMS_WEBHOOK_URL`) | alerts, drill | e-mail only; webhook skipped if empty |
| H7 | Budget amount and e-mail (`AZ_BUDGET_AMOUNT`, `AZ_BUDGET_EMAIL`), `AZ_APIM_PUBLISHER_EMAIL`/`NAME` | infra | budget skipped if empty |
| H8 | D34 exposure choice: keep key-locked external ingress for the 11 gateway backends + `billing-mcp` (default, works with APIM Consumption), or require literal internal-only ingress (needs a VNet-capable APIM tier and a VNet Container Apps environment: more cost and provisioning time) | infra, gateway, deploy | key-locked external |
| H9 | Rights of the person running `provision.sh`: it assigns roles, so Owner or User Access Administrator on the resource group is required (plus Cognitive Services / Search resource creation quota) | infra | assumed present |
| H10 | Whether a Docker engine will ever be available to verify `docker-compose.yml` | containers | stays UNVERIFIED |
| H11 | Spec ambiguities decided here that the human may overrule: critical-alert acknowledgement target (`CRITICAL_ACK_TARGET_MIN`=10, spec says "target time"), approval timeout 30 min, no-show grace 30 min, JWT lifetime 30 min, seed volumes (D32), Foundry-hosted agent = Billing and Insurance (spec allows Lab Results), Python 3.12 instead of 3.11, Billing agent autonomy read as L2 per spec table (D40) | various | values in section 4 |
| H12 | Container App name prefix (`AZ_APP_PREFIX`) and identity prefix (`AZ_IDENTITY_PREFIX`) | infra, deploy | empty app prefix, identity prefix `id-sh` |
