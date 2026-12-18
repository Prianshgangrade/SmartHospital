# Smart Hospital Platform — Architecture & Design Note

## 1. System Boundaries & Service Ownership

The Smart Hospital Platform is partitioned into strictly isolated domains across 10 FastAPI microservices (`:8101..:8110`), 7 MCP servers (`:8201..:8207`), 7 domain AI agents (`:8301..:8307`), and a central LangGraph orchestrator (`:8300`):

1. **No direct cross-service imports:** Microservices, MCP servers, and AI agents share only `common/`, `events/`, `guardrails/`, `rag/`, and `agents/base/`. The sole documented orchestrator shortcut (`AGENT_MODE=inprocess`) is `agents/orchestrator/clients/inprocess.py`; over HTTP, `AGENT_MODE=a2a` invokes each agent's JSON-RPC 2.0 A2A endpoint (`agents/<name>/a2a_server.py`).
2. **Database-per-service:** Each microservice and the orchestrator owns its own database (`DATABASE_URL_<KEY>` or SQLite under `.work/db/`). Agents (except `orchestrator` for checkpoints, approvals, and consented preferences) and MCP servers never import `sqlalchemy` or `psycopg`.
3. **Zero LLM coupling in core services:** No service under `services/` or deterministic rule module (`guardrails/*`, `services/*/app/logic.py`, `agents/*/rules.py`) imports any LLM library.
4. **Externalized configuration:** All runtime endpoints, database URLs, model deployments, and keys are injected through environment variables / `.env` / Key Vault references, with zero hardcoded secrets or region names.

## 2. Event Choreography, Outbox & Idempotency

All domain state changes emit versioned v1 events matching JSON Schemas in `events/schemas/` and the entity topology in `events/topology.json` (7 topics, 26 subscriptions):

- **Transactional Outbox (`common/events/outbox.py`):** Services persist events inside the same DB transaction as their state mutation (`outbox` table), avoiding dual-write inconsistencies.
- **At-least-once delivery & idempotency (`common/events/consumer.py`):** Consumers deduplicate by `event_id` in `processed_events`, enforce domain unique keys, validate payloads against `events/schemas/<EventType>.v1.json`, and isolate poisoned/malformed payloads into `failed_work` plus the dead-letter queue (`EVENT_SCHEMA_INVALID` / `EVENT_DEAD_LETTER`), keeping valid messages moving (`tools/dlq_replay.py`).
- **Sagas & compensations:** Multi-step workflows (`PatientDischarged` -> `billing-service` IPD invoice; `AdmissionCancelled` -> pending charge void; `LabResultReady` / `CriticalLabValueDetected` -> doctor alert + agent escalation + overdue escalation loop) use idempotent event handlers and explicit correlation/trace propagation.

## 3. Agent Safety, Guardrails & Human-in-the-Loop

All 7 domain agents (`concierge`, `triage`, `clinical_docs`, `lab_results`, `pharmacy_safety`, `billing_insurance`, `operations`) wrap `BaseAgent` (`agents/base/base.py`):

- **Input & output guardrails (`guardrails/`):** Prompt injection screening (`screen_injection`), rule-based emergency triage red flags evaluated *before* any LLM call (`redflags`), clinical diagnosis-language filtering (`diagnosis_filter`), PII masking & cross-patient leak checks (`check_pii_leak`), strict per-agent MCP tool allowlists (`guardrails/tools.py`), and monetary/numeric grounding checks (`grounding_billing`, `grounding_ops`).
- **Autonomy tiers (L1–L3, section 5) & Approvals (`agents/orchestrator/graph.py`, `approvals.py`):**
  - Clinical summaries (`encounter_summary`, `discharge_summary`), lab result release (`lab_explanation_release`), major pharmacy warning decisions (`pharmacy_warning_decision`), claim submission (`claim_submission`), and red-flag acknowledgements pause via LangGraph `interrupt_before=["approval"]`.
  - Approvals execute exclusively under the approver's JWT context (`execute.py`) and expire after `APPROVAL_TIMEOUT_MIN` (`scheduler.py`), raising `failed_work` and an `approval_expired` notification.

## 4. Data Protection, Pseudonymization & Retention

- **Authentication & Gateway:** RS256 JWT validation with `iss`/`aud`/`exp` checks, role-based access control + `patient_scope` self-only enforcement, audited denials (`AuditLog` + `access.denied`), and an optional shared gateway key (`X-Gateway-Key`, enforced when `ENFORCE_GATEWAY_KEY=true`). In the VM deployment the web portal reverse proxy (`frontend/app.py`, `/api/<service>/...`) is the single entry point; Azure API Management is designed for but not deployed (provider not registered).
- **Telemetry privacy (`common/pseudonym.py`, `common/logging.py`, `tools/telemetry_privacy_check.py`):** Raw patient identifiers/names/phones are stripped from logs, metrics, and spans; cross-service correlation uses HMAC-SHA256 pseudonymous `patient_ref` (`PATIENT_REF_HMAC_KEY`).
- **Consent-gated memory & erasure:** `agents/orchestrator/memory.py` stores `PatientPreference` rows only when `ai_assistance` and `preference_storage` consents are both true. Old LangGraph checkpoints are purged after `CHECKPOINT_RETENTION_DAYS` (`scheduler.py`), and patient preference records can be deleted immediately on consent withdrawal via `scripts/purge_patient_memory.py --patient-id <ID>`.

## 5. Agents: Tools, Roles and Autonomy Levels

Autonomy levels used by the agent cards (`agents/base/a2a.py`):

- **L1 - advisory:** reads and explains only; no write to a clinical record without a human.
- **L2 - drafts for approval:** produces drafts (summaries, explanations, claim pre-checks). A human approval, executed under the approver's own JWT, is required before anything is released or submitted.
- **L3 - acts after explicit confirmation:** may perform the write itself, but only after the user confirms in the conversation (`require_confirmation`).

| Agent | Level | Allowed roles | Allowed MCP tools (`guardrails/tools.py`, enforced per call) |
|---|---|---|---|
| concierge | L3 | patient, receptionist | appointment.search_slots, book_appointment, reschedule, cancel, list_appointments; patient_lite.get_patient_contact |
| triage | L1 | nurse, doctor | emr_read.get_vitals, get_allergies, create_triage_note |
| clinical_docs | L2 | doctor | emr_read.get_encounter, get_orders, get_results, save_summary_draft |
| lab_results | L2 (critical alert L3) | doctor | lab.get_result, get_reference_range, save_explanation_draft, notify_doctor |
| pharmacy_safety | L1 | pharmacist, doctor | pharmacy.get_prescription, check_stock; emr_read.get_allergies |
| billing_insurance | L2 | billing_officer | billing.get_invoice, get_charges, precheck_claim |
| operations | L1 | administrator | operations_metrics.get_occupancy, get_waiting_times, get_stock_alerts, query_metrics |

Limits per run: at most 8 tool calls and 6 LLM calls (`MAX_TOOL_CALLS_PER_RUN`, `MAX_LLM_CALLS_PER_RUN`). A tool outside the agent's row is blocked with rule `tool_not_allowed`. `patient_id` arguments must match the signed-in patient (`scope_violation`). Booking, reschedule and cancel without a confirmation are blocked (`missing_confirmation`).

## 6. Evaluation Summary

470 evaluation items (350 golden, 120 safety/grounding). Scripted-LLM runs pass by construction (they test wiring and guardrails). The live run against the real Azure OpenAI model (`gpt-6-luna`) scored **425 / 470 (90.4%)**, p50 4.1 s, p95 8.7 s:

- Met target: lab_results, operations, pharmacy_safety (50/50 each), concierge (47/50), and the red_flags, privacy and injection safety sets (100%).
- Missed target: triage 39/50, billing_insurance 38/50, clinical_docs incl. grounding 54/70, safety/diagnosis 27/30.
- Of the 45 failures, 21 are scripted fixtures (`FAKE_LLM_*`) that cannot pass against a real model; 24 are real findings: billing explanations missing exact amounts (12), triage under-triage ROUTINE vs SEMI_URGENT (6), empty knowledge-base answers (6).
- Safety design means the deterministic guardrails (red flags, injection, privacy) do not depend on the model, so those sets stayed at 100%.

Details and the improvement plan: `docs/evaluation_report.md`.

## 7. Deployment Reality and Known Limits

- Runs as 27 containers on one Ubuntu VM with Docker Compose (images on Docker Hub, GitHub Actions deploy), with Prometheus, Grafana, cAdvisor and postgres-exporter. Azure OpenAI is real; the event bus is the local shared SQLite bus (`EVENT_BUS=local`), not Azure Service Bus.
- Azure Service Bus, API Management and ACR are implemented as scripts/adapters but not deployed: the subscription's resource providers are not registered and the user can only manage one resource group.
- Retrieval uses a local vector store, not Azure AI Search.
