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
- **Autonomy tiers (L1–L4) & Approvals (`agents/orchestrator/graph.py`, `approvals.py`):**
  - Clinical summaries (`encounter_summary`, `discharge_summary`), lab result release (`lab_explanation_release`), major pharmacy warning decisions (`pharmacy_warning_decision`), claim submission (`claim_submission`), and red-flag acknowledgements pause via LangGraph `interrupt_before=["approval"]`.
  - Approvals execute exclusively under the approver's JWT context (`execute.py`) and expire after `APPROVAL_TIMEOUT_MIN` (`scheduler.py`), raising `failed_work` and an `approval_expired` notification.

## 4. Data Protection, Pseudonymization & Retention

- **Authentication & Gateway:** RS256 JWT validation with `iss`/`aud`/`exp` checks, role-based access control + `patient_scope` self-only enforcement, audited denials (`AuditLog` + `access.denied`), and APIM gateway pre-checks (`X-Gateway-Key`, payload size, per-key rate limits).
- **Telemetry privacy (`common/pseudonym.py`, `common/logging.py`, `tools/telemetry_privacy_check.py`):** Raw patient identifiers/names/phones are stripped from logs, metrics, and spans; cross-service correlation uses HMAC-SHA256 pseudonymous `patient_ref` (`PATIENT_REF_HMAC_KEY`).
- **Consent-gated memory & erasure:** `agents/orchestrator/memory.py` stores `PatientPreference` rows only when `ai_assistance` and `preference_storage` consents are both true. Old LangGraph checkpoints are purged after `CHECKPOINT_RETENTION_DAYS` (`scheduler.py`), and patient preference records can be deleted immediately on consent withdrawal via `scripts/purge_patient_memory.py --patient-id <ID>`.
