# Error catalogue

Generated from 07-observability section 5.2 (`python monitoring/apply.py catalogue` checks the source). Codes are the typed exceptions of `common/errors.py`; HTTP statuses match 02 section 0.6.

Error body (all components): `{"error":{"code":"<CODE>","message":"<safe text>","correlation_id":"<id>"}}`.

`Alert?`: `no` never; `sustained` = covered by ALR-002 (failure rate) or the named alert when it persists; `spike` = ALR-010/ALR-011; `always` = alert on any occurrence. Alert ids map to sections of `monitoring/runbook.md`.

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

Domain codes of 02 section 0.6 not listed above (`INVALID_STATE`, `SLOT_NOT_AVAILABLE`, `DUPLICATE_PATIENT`, `BED_OCCUPIED`, `ADMISSION_NOT_CANCELLABLE`, `INSUFFICIENT_STOCK` = 409; `RULE_VIOLATION` = 422; `METHOD_NOT_ALLOWED` 405, `PAYLOAD_TOO_LARGE` 413, `RATE_LIMITED` 429) are raised with the same retry/alert flags as their base: no retry, no alert.

## Recording rules

| Where | Rule |
|---|---|
| active span | `record_error(exc, code)`: exception event, status ERROR, attributes `error.code`, `error.retryable` |
| log | one `error.raised` line where the error leaves the component (ERROR for 5xx, WARNING for 4xx) with `error_code`, `exception`, `status` |
| metrics | `sh.auth.failures` for 401/403; `sh.events.dead_lettered`; `sh.llm.errors`; `sh.agent.runs{failed}` |
| failed_work | consumer writes a row BEFORE dead-lettering; malformed envelopes (`EVENT_SCHEMA_INVALID`) can only be discarded, not re-driven |
