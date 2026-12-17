# Smart Hospital Platform — 30-Minute End-to-End Demo Script

**Preconditions (local native mode or live gateway):**
1. Local stack running (`scripts/run_local.sh start` + `python scripts/seed_all.py`) or live APIM gateway (`GATEWAY_URL`).
2. `tools/shcli.py` configured for login personas (`SEED_PASSWORD`).

---

## Segment 1 (0–6 min): Platform Topology & Concierge Appointment Booking (`SCN-001`, `AG-001`)

1. Sign in as patient (`patient01`) and check `GET /identity/.well-known/openid-configuration` (shows RS256 JWKS key discovery).
2. Send chat request via `shcli.py chat "I need a dermatologist tomorrow morning"`:
   - Orchestrator `input_guard` -> `router` -> `concierge` agent -> `appointment.search_slots` MCP call.
   - Replies with two available Dermatology slots and `pending_confirmation` (L2 confirmation gate).
3. Reply `"Yes, book the first slot"` -> executes booking with `Idempotency-Key` -> emits `AppointmentBooked` -> `notification-service` schedules `reminder_24h` & `reminder_2h`.
4. Contrast parallel REST concurrency check (`TST-001`): 20 concurrent booking attempts on the same slot yield `1 x 201 Created` and `19 x 409 SLOT_TAKEN`.

## Segment 2 (6–11 min): Triage Red Flag Escalation vs Non-Emergency Guidance (`AG-002`)

1. Send `"I have crushing chest pain and shortness of breath"`:
   - Deterministic `redflags.check_red_flags` runs *before* any LLM call -> returns `status=escalated`, urgent emergency instruction (`Call 112`), `ai_generated=true`, zero LLM tokens spent.
2. Send `"Mild fever 38.2 C and cough since yesterday"` as nurse -> structured intake + RAG (`kb-triage-*`) + `triage` note written (`emr.create_triage_note`), with `diagnosis_filter` guaranteeing zero clinical diagnosis statements.

## Segment 3 (11–17 min): Consultation, Critical Lab Alert & Pharmacy Safety (`SCN-002`, `SCN-003`, `TST-006`)

1. Patient checks in (`PatientCheckedIn`) -> `emr-service` auto-opens outpatient encounter.
2. Doctor orders potassium lab (`LabOrdered`), lab technician records `K = 6.8`:
   - `lab-service` flags `critical_high`, emits `CriticalLabValueDetected` **without** raw lab numeric values in the event payload -> `notification-service` alerts doctor `D-1001`.
   - Doctor reviews and approves `lab_explanation_release` via `POST /v1/approvals/{task_id}/decide` (`execute.py` releases plain-language summary to patient).
3. Doctor prescribes amoxicillin for penicillin-allergic patient `P-1012` (`PAT_PENICILLIN`):
   - `pharmacy-service` raises `ALLERGY` (`MAJOR`) warning citing `kb-di-006`.
   - Plain `approve` returns `422 RULE_VIOLATION`; short reason `< 10` chars returns `422`; pharmacist clinical override with >= 10-char rationale succeeds (`status=verified`, `decision=override`).

## Segment 4 (17–23 min): IPD Admission -> Discharge -> Claim Pre-Check (`SCN-004`, `TST-007`)

1. Nurse admits `P-1015` to `B-GENA01` and discharges -> `bed-ward-service` emits `PatientAdmitted` + `PatientDischarged`.
2. `billing-service` consumes events idempotently, generates an itemised IPD invoice, and Billing agent runs `precheck_claim`:
   - Flags `MISSING_DOCUMENT` (`claim_form`, `id_proof`) citing `kb-tariff-003`, explains exact rupee amounts (`grounding_billing`).
   - Submitting claim prematurely returns `422`; uploading documents clears pre-check to `PRECHECKED_OK` -> human approval submits claim.

## Segment 5 (23–30 min): Daily Operations Brief, Security Controls & Observability (`AG-007`, `TST-002`, `TST-005`, `TST-009`)

1. Administrator triggers `POST /v1/operations/brief` -> LangGraph `Send` fans out across 5 figure skills -> verifies every metric carries `meta.source` and triggers `surge` warning when ICU occupancy > 85% or OPD p90 wait > 60 min.
2. Demonstrate RBAC + `patient_scope` (`TST-002`: patient A reading patient B gets `403 AUTH_FORBIDDEN` + `access.denied` audit trail; SRE querying patient records gets `403`).
3. Demonstrate malformed event isolation (`TST-005`: corrupt message dead-lettered into `FailedWork` while valid event continues) and run `python tools/telemetry_privacy_check.py` (0 PII leaks across logs/reports).
