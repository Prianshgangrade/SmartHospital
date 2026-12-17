# 04 - Data Models

Ground truth for every database table, id format, enum storage, constraint, index, the Azure AI Search index, Blob containers, Key Vault secret names and the synthetic-data file formats of the Smart Hospital Platform (CityCare, fictional, synthetic data only, training exercise). Names of components, ports, decisions (`D<n>`) and env vars come from `01-architecture.md`; endpoint ids (`pt1`, `ap2`, ...) from `02-api-contracts.md`; events from `03-events.md`; enums, state machines and formulas from `05-domain-rules.md`. Authority when files disagree: 01 > 05 > 02 > 03 > 04 > 06 > 07 for structure and names. Section 16 lists every place where 02/03 differ from 05 and states what the DATABASE stores (05 wins) and how the API/event value is derived; sections 2-12 are written to the database values.

Reading guide: tables use compact type names (section 0.2). `Null` = `N` (NOT NULL) or `Y` (nullable). Notes carry the trace to an endpoint id / event, the data class tag `[PHI]` / `[PII]` (05 2.1; untagged = INTERNAL) and CHECK/FK details. `FK` is only ever to a table of the SAME database (database-per-service, D6); a reference to another service's entity is a plain id column with NO FK.

## 0. Conventions

### 0.1 Database, naming, files

| Item | Rule |
|---|---|
| Engine | Azure Database for PostgreSQL Flexible Server 16, one database + one login role per component (01 section 1, D6, D26). Unit tests: SQLite in memory with the SAME SQLAlchemy models (D2). |
| Naming | `snake_case`, plural table names (`appointments`), singular column names, `_id` suffix for ids, `_at` for timestamps, `_date` for dates, `_minor` for money, `_json` for JSON columns, `_sub` for a JWT subject, `_key` for derived lookup keys. |
| Constraint names | SQLAlchemy `MetaData(naming_convention=...)` in `common.db.Base`: `pk_%(table_name)s`, `fk_%(table_name)s_%(column_0_name)s`, `uq_%(table_name)s_%(column_0_name)s`, `ck_%(table_name)s_%(constraint_name)s`, `ix_%(table_name)s_%(column_0_name)s`. CHECK names below are the short suffix. |
| Model files | `services/<key>/app/models.py` (SQLAlchemy 2 `Mapped[...]` style, one class per table); standard tables come from mixins/classes in `common/db.py` (`OutboxRow`, `ProcessedEvent`, `AuditLog`, `FailedWork`, `IdempotencyKey`). Orchestrator: `agents/orchestrator/models.py`. |
| Alembic layout | `services/<key>/migrations/` (`env.py`, `script.py.mako`, `versions/`) + `services/<key>/alembic.ini`; orchestrator: `agents/orchestrator/migrations/`. Revisions: `0001_initial` (all tables of this file for that DB, standard tables first; ends with `common.db.grant_app_role()`), `0002_reference_data` (only where section 15.2 says a reference file exists), later changes `0003_...`. `env.py` reads `DATABASE_URL` (admin login supplied by `scripts/migrate.sh`, D26) and `target_metadata = models.Base.metadata`. Services never create tables at startup. |
| Tests | `Base.metadata.create_all()` on in-memory SQLite builds the schema for unit tests. One test per service (`test_<KEY>_schema`, group `common`/service) asserts: (1) all tables of its section exist after `create_all`; (2) `alembic upgrade head` on a temp SQLite file yields the same table + column names as the metadata (portable migrations); (3) every CHECK value list equals the Python enum in `common/domain.py` (single source of the enum values of section 0.5). |
| Orphan rule | Every column traces to an API field, an event field, a rule of 05 or the standard-table needs of D18/D19/D24/D25; a column with no trace is a defect. |

### 0.2 Portable types (everything must stay valid on SQLite and PostgreSQL)

| Short name | SQLAlchemy | PostgreSQL | Notes |
|---|---|---|---|
| `id` | `String(32)` | varchar(32) | prefixed opaque id (0.3) |
| `uuid` | `String(36)` | varchar(36) | event ids, canonical lowercase; NOT the PG `uuid` type |
| `str(n)` | `String(n)` | varchar(n) | |
| `text` | `Text` | text | |
| `int` / `bigint` | `Integer` / `BigInteger` | integer / bigint | autoincrement PKs: `Integer`, or `BigInteger().with_variant(Integer, "sqlite")` where a table says `bigint` autoincrement |
| `minor` | `BigInteger` | bigint | money in integer minor units (paise), currency `INR`; never Float/Numeric (05 conventions) |
| `float` | `Float` | double precision | clinical values (lab values, vitals, doses) only; comparisons use the same parsed float on both sides |
| `bool` | `Boolean` | boolean | |
| `date` | `Date` | date | calendar date (local meaning stated per column) |
| `ts` | `common.db.UTCDateTime` (`DateTime(timezone=True)` + TypeDecorator) | timestamptz | stored UTC; binding a naive datetime raises; reading always returns an aware UTC `datetime` (SQLite returns naive: the decorator re-attaches UTC) |
| `json` | `common.db.JSONType` = `JSON().with_variant(JSONB, "postgresql")` | jsonb | lists/objects of ids and codes; never queried with JSON operators except where a note says so (keeps SQLite portable) |

Forbidden (not portable): native PG `ENUM`, `UUID`, `ARRAY`, `INET`, `Numeric` for money, server-side defaults such as `now()` / `gen_random_uuid()`, PG-only functions in models, `ON CONFLICT` outside SQLAlchemy's dialect-aware `insert().on_conflict_do_nothing()`. Timestamps and ids are ALWAYS set by application code (`common.clock.now()`, `common.ids.new_id()`) so the fake clock and tests work; only `Boolean`/`Integer` literal defaults are written as `default=` (ORM-side) and as `server_default` only for NOT NULL columns added by a later migration.

Partial unique indexes use `Index(..., unique=True, postgresql_where=<expr>, sqlite_where=<expr>)` (both dialects support them). Row locking uses `select(...).with_for_update(skip_locked=True)` (emits nothing on SQLite).

### 0.3 Ids and display ids

Every entity id is `<PFX>-<token>`, matching 02 `^[A-Z]{1,4}-[0-9A-Za-z]{4,16}$`. The id IS the display id (there is no separate UUID/display pair).

| Rule | Decision |
|---|---|
| Generator | `common.ids.new_id(prefix) -> str`: `prefix + "-" + 8 characters` drawn with `secrets.choice` from the Crockford base32 alphabet `0123456789ABCDEFGHJKMNPQRSTVWXYZ` (no I, L, O, U). Example `A-7K2Q9M4X`. No coordination between replicas, no sequence table, no hot row; 32^8 ~ 1.1e12 values per prefix so collisions are ignored (a PK violation would surface as `DB_CONFLICT`). Tests may call `common.ids.seed(n)` for reproducible ids. |
| Where generated | By the OWNING service at insert time (application code), except ids that are shared by design and created elsewhere: `order_id` (created by EMR, reused by Lab), `prescription_id` (created by EMR, reused by Pharmacy), `admission_id` (bed_ward), `invoice_id` (billing). Consumers copy the id from the event, never mint a new one for the same entity. |
| Natural keys (not prefixed) | `test_code` (`HGB`, `K`, ...), `tariff_code` (`CONS-DERM`), `template_code`, `username`, `role`, department `code` (`DERM`), ward `code` (`GEN_A`), `client_id` (component name). |
| Events | `event_id` and `idempotency_keys.key` are UUID strings (not prefixed). `patient_ref` is `p_` + 12 hex (D39). |
| Prefix registry | Single list for the whole platform (02 0.3 plus the additions marked `new`): `U` user, `P` patient, `D` doctor, `DEP` department, `SL` slot, `A` appointment, `WL` waiting entry, `E` encounter, `VT` vitals, `N` note, `DG` diagnosis, `AL` allergy, `LO` lab order, `SMP` sample, `CA` critical alert, `RS` result set / `result_ref` (new), `RX` prescription, `DRF` AI summary draft, `DRG` drug, `DSP` dispense, `CH` charge, `INV` invoice, `PAY` payment, `CL` claim, `CD` claim document, `PC` claim pre-check, `W` ward, `B` bed, `ADM` admission, `NTF` notification, `TASK` approval task, `RUN` orchestrator run, `CV` conversation, `BR` operations brief, `FW` failed_work row, `AU` audit row. `AL` is the allergy prefix and `CA` the critical-alert prefix everywhere (03 examples that show `AL-9001` for an alert are illustrative only). |
| Sequence-like ids that must not exist | No code may rely on ids being ordered or dense; ordering uses `created_at`/`seq` columns. |

### 0.4 Time, soft delete, retention

- All timestamps are UTC (`ts`), set by `common.clock.now()`. Local dates (`HOSPITAL_TZ`, D38) are stored only in `date` columns whose note says "local".
- No soft delete anywhere. Rows are never deleted except: `outbox` sent rows (7 d, REL-10), `processed_events` (15 d, REL-15), `idempotency_keys` (24 h, D25), orchestrator checkpoints (`CHECKPOINT_RETENTION_DAYS`, D22), `slot_claims` of cancelled/rescheduled appointments (05 4.1). Terminal states (`CANCELLED`, `VOID`, `DISCHARGED`, ...) are status values. The clinical record and `audit_log` are kept (retention + deletion procedure is documented in the design note, spec 6.3).
- Optimistic concurrency only where an API exposes it: `appointments.version` (ap5 `version?`). No other `version` columns.

### 0.5 Enum storage

| Rule | Decision |
|---|---|
| Storage | Enums are `str(n)` + a named CHECK `ck_<table>_<column>` listing the values; the lists are exactly the Python enums in `common/domain.py` (test in 0.1). No PG enum type. |
| Spelling | The value stored is the spelling used in 05 (section 3.0 or a fixture/rule that shows a value): UPPER_SNAKE for enums first defined in 05, lower-case for the enums 05 keeps from 01 (`audit_log.action`, `failed_work.*`, `scheduled_notifications.*`, `critical_alerts.status`, `approval_tasks.*`, metric-dimension values). Enums that 05 does not define keep the 02/03 lower-case spelling (e.g. `urgency`, `priority`, `sample_type`, `discharge_type`, `diagnosis.type`, `invoice.type`, `payer_type`). |
| API/event mapping | 02/03 spell several of these differently (02 writes lower-case statuses; 03 has `portal` vs 02 `patient`). The mapping is in section 16; the API layer converts, the DB never stores two spellings. |

### 0.6 Sensitive columns

| Class | Rule |
|---|---|
| Encryption at rest | Azure Database for PostgreSQL and Storage use service-managed AES-256 encryption at rest; TLS in transit (`sslmode=require`, D45). No other crypto is required. |
| Field-level encryption (stretch, spec 6.3) | Candidates: `patient_insurance.policy_id`, `patient_insurance.member_id`, `patients.phone`, `patients.email`. Not built. The swap point is a `common.db.EncryptedString` TypeDecorator (Fernet, key = Key Vault secret `field-encryption-key`, section 14.2 stretch list); a column using it keeps the same name and becomes `text`. Searchable columns (`phone`, `dup_key`) would need blind indexes, which is why the stretch is optional. |
| Never stored | Plain passwords (only argon2id hash), JWT tokens, client secrets (only hash), AOAI/Search keys, LLM prompts and completions (not persisted at all; only token counts), invoice PDF bytes (Blob only). |
| Never in telemetry | Every `[PHI]`/`[PII]` column (05 2.2). `patient_id` is allowed in DB rows and event `data`, never in logs/spans/metrics (D39). |
| DB role | Login role `<db>_app` gets SELECT/INSERT/UPDATE/DELETE on all tables except `audit_log` (INSERT + SELECT only) by `common.db.grant_app_role()` (D26). |

## 1. Standard tables present in EVERY database

Created by `0001_initial` of all 11 databases (identity, patient, doctor_staff, appointment, emr, lab, pharmacy, billing, bed_ward, notification, orchestrator) from `common/db.py`. Services that publish nothing (identity, doctor_staff, notification, orchestrator) still have the empty `outbox` for uniformity (03 3.1). Defined once here; sections 2-12 do not repeat them.

### 1.1 `outbox` (D24, 03 4.1, 07 X01/X02; populated by `common.outbox.add()` in the business transaction)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `seq` | bigint autoincrement | N | auto | PK; relay order |
| `event_id` | uuid | N | | UNIQUE; envelope `event_id` |
| `event_type` | str(64) | N | | PascalCase; must belong to this service's topic (REL-02) |
| `topic` | str(64) | N | | resolved from `events/topology.json` at insert |
| `event_version` | int | N | 1 | |
| `payload_json` | text | N | | the full envelope as compact UTF-8 JSON, exactly the bytes published (NOT jsonb: key order must not change) |
| `correlation_id` | str(64) | N | | copy of the envelope field (07) |
| `traceparent` | str(55) | N | | copy of the envelope field (REL-32) |
| `status` | str(8) | N | `pending` | CHECK `status` in (`pending`,`sent`) |
| `attempts` | int | N | 0 | failed publish attempts |
| `last_error_code` | str(32) | Y | | `EVENT_PUBLISH_FAILED` |
| `next_attempt_at` | ts | N | | initially `created_at`; backoff per REL-05 |
| `failed_work_id` | id | Y | | set once when `attempts >= 10` (REL-06) |
| `created_at` | ts | N | | |
| `sent_at` | ts | Y | | NULL while `pending` (07 X01 counts `sent_at IS NULL`); CHECK `sent_consistency`: `(status='sent') = (sent_at IS NOT NULL)` |

Indexes: `ix_outbox_relay (status, next_attempt_at, seq)`; `ix_outbox_sent_at (sent_at)` (hourly purge). Rows older than `OUTBOX_RETENTION_DAYS` (7) with status `sent` are deleted by the relay loop.

### 1.2 `processed_events` (idempotent consumers, D25, REL-11; populated by `common.consumer.ConsumerRunner` in the handler transaction)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `event_id` | uuid | N | | |
| `consumer` | str(64) | N | | subscription name (`emr-service`, `operations-agent`, ...) |
| `processed_at` | ts | N | | |

PK `(event_id, consumer)`. Index `ix_processed_events_at (processed_at)`; hourly purge of rows older than 15 days (REL-15).

### 1.3 `audit_log` (D18; written by `common.audit.record()` inside the business transaction; read by `GET /v1/audit`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `audit_id` | id | N | | PK `AU-...` |
| `ts` | ts | N | | |
| `actor_sub` | str(64) | N | | JWT `sub` (`U-...` or `svc:<component>`) |
| `actor_role` | str(20) | N | | JWT `role` (includes `service`) |
| `via` | str(24) | Y | | agent key from `X-Via-Agent` |
| `action` | str(8) | N | | CHECK `action` in (`read`,`write`,`deny`) |
| `resource_type` | str(40) | N | | e.g. `patient`, `appointment`, `session`, `service_token`, `lab_result`, `failed_work` |
| `resource_id` | str(64) | N | | entity id; `*` for list reads |
| `patient_ref` | str(14) | Y | | `p_` + 12 hex, never `patient_id` (D39) |
| `purpose` | str(64) | N | | 05 permission code used (05 1.4 item 5) or the `X-Purpose` value (02 section 14); default per 02 0.7 |
| `outcome` | str(64) | N | | 05 1.4: `OK`, `OK:<n>` (list reads, count), `FORBIDDEN`, `FAILURE`; API filter `outcome=success\|failure` (02 0.8) maps success = starts with `OK`, failure = anything else |
| `correlation_id` | str(64) | N | | |
| `trace_id` | str(32) | Y | | 32 hex |
| `source_ip` | str(45) | Y | | caller address as seen by the service (gateway forwards `X-Forwarded-For`; first value) |

Indexes: `ix_audit_log_ts (ts)`, `ix_audit_log_actor (actor_sub, ts)`, `ix_audit_log_patient (patient_ref, ts)`, `ix_audit_log_action (action, ts)`. Append-only: no UPDATE/DELETE code path; DB role has INSERT + SELECT only; additionally an ORM `before_update`/`before_delete` listener on `AuditLog` raises `RuntimeError` (so a unit test proves the rule on SQLite). Identity writes sign-in, token-issue and denial rows here (02 13). Contains no PII/PHI values.

### 1.4 `failed_work` (D19; written by consumers, relay, schedulers, orchestrator; read/re-driven via `/v1/admin/failed-work*`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | id | N | | PK `FW-...` |
| `kind` | str(16) | N | | CHECK `kind` in (`event`,`notification`,`approval`,`job`) |
| `ref` | str(64) | N | | `event_id` (or broker message id when unparseable), notification id, task id, job name |
| `error_code` | str(40) | N | | e.g. `EVENT_DEAD_LETTER`, `EVENT_PUBLISH_FAILED`, `DEP_UNAVAILABLE`, `APPROVAL_EXPIRED`, `NO_CONTACT` |
| `detail` | str(500) | N | `''` | codes/ids only, no PII (`<subscription>: <reason>: <description>`) |
| `envelope_json` | text | Y | | `kind=event` only, only when valid JSON and <= 16 KB (events hold ids, no PHI); NEVER returned by the API |
| `correlation_id` | str(64) | Y | | |
| `attempts` | int | N | 1 | re-drive failure adds 1 |
| `status` | str(10) | N | `failed` | CHECK `status` in (`failed`,`resolved`,`discarded`) |
| `discard_reason` | str(500) | Y | | body `reason` of `.../discard` (02 0.8) |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |
| `resolved_at` | ts | Y | | set on `resolved` or `discarded` |
| `resolved_by_sub` | str(64) | Y | | |

Indexes: `ix_failed_work_status (status, kind, created_at)`, `ix_failed_work_ref (kind, ref)`. Gauge `sh.failed_work.open` (07 X05) = rows with status `failed`, grouped by kind.

### 1.5 `idempotency_keys` (D25; written by `common.idempotency` in the same transaction as the operation)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `key` | str(64) | N | | header `Idempotency-Key` (UUID) |
| `actor_sub` | str(64) | N | | |
| `method` | str(8) | N | | |
| `route` | str(200) | N | | route TEMPLATE (`/v1/appointments`, `/v1/lab/orders/{order_id}/results`) plus the concrete path param values joined as `?p=<value>` when the template has any, so two orders never share a key scope |
| `request_hash` | str(64) | N | | sha256 hex of method + route + canonical JSON body |
| `status_code` | int | N | | stored response status |
| `response_json` | text | N | | stored response body (may be PHI: same class as the resource; purged after 24 h) |
| `created_at` | ts | N | | |

PK/UNIQUE `(key, actor_sub, method, route)`; index `ix_idempotency_created (created_at)`; purge rows older than 24 h. Same key + same hash -> replay with `Idempotent-Replay: true`; different hash -> 422 `IDEMPOTENCY_KEY_REUSED`. A concurrent duplicate that loses the unique-insert race rolls back and re-reads the winner's stored response (never a 500).

## 2. Identity service (database `identity`, role `identity_app`)

Owns users, service clients, sign-in/token audit. Publishes nothing, consumes nothing. Signing key is a Key Vault secret, not a table.

### 2.1 `users` (id7 create, id8 list, id9 update, id1 login, id2 me)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `sub` | id | N | | PK `U-...`; JWT `sub` |
| `username` | str(64) | N | | as entered; [PII] (staff + patient login name) |
| `username_key` | str(64) | N | | `username.lower()`; UNIQUE; login lookup key (02 id1: case-insensitive); duplicate -> 409 `DB_CONFLICT` |
| `display_name` | str(120) | N | | [PII] |
| `role` | str(20) | N | | CHECK `role` in the 9 user roles (NOT `service`): `patient`,`receptionist`,`doctor`,`nurse`,`lab_technician`,`pharmacist`,`billing_officer`,`administrator`,`sre` |
| `password_hash` | str(255) | N | | argon2id (or bcrypt cost 12); never returned |
| `patient_id` | id | Y | | role `patient` only; JWT claim `patient_id`; NO FK (patient DB) |
| `doctor_id` | id | Y | | role `doctor` only; JWT claim `doctor_id`; NO FK |
| `active` | bool | N | true | id9 |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |
| `last_login_at` | ts | Y | | set by id1 success |

Constraints: UNIQUE(`username_key`); CHECK `binding`: `(patient_id IS NULL OR role='patient') AND (doctor_id IS NULL OR role='doctor')` (422 `RULE_VIOLATION` in the API before the DB check). Index: `ix_users_role (role, active)`. Bootstrap: when the table is empty at startup identity inserts `admin1` (role `administrator`, password `SEED_PASSWORD`).

### 2.2 `service_clients` (id4 client credentials; seeded at identity bootstrap from Key Vault `<component>-client-secret`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `client_id` | str(64) | N | | PK = component name (`notification-service`, `orchestrator`, ...) = token `sub` suffix |
| `secret_hash` | str(255) | N | | argon2id of the secret; never returned |
| `allowed_scopes_json` | json | N | `[]` | list of scope strings (05 1.5 / 02 1.4); token `scope` = granted subset |
| `active` | bool | N | true | |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |

11 rows (10 services + orchestrator). Token issue and failures are `audit_log` rows (`resource_type=service_token`).

## 3. Patient service (database `patient`, role `patient_app`)

Owns patients, consents, insurance. Publishes `PatientRegistered` (`patient-events`). Every endpoint is audited (D18).

### 3.1 `patients` (pt1 create, pt2 duplicate-check, pt3 search, pt4 get, pt5 update, pt6/pt7 consent, pt8 contact)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `patient_id` | id | N | | PK `P-...` |
| `full_name` | str(120) | N | | [PII] |
| `name_key` | str(120) | N | | 05 4.2 normalisation of `full_name` (NFKD, accents removed, lower, `[a-z0-9 ]`, whitespace collapsed); pt3 `q` matches `name_key LIKE '%<normalised q>%'` |
| `date_of_birth` | date | N | | [PII]; must be in the past; `age_years` is computed, never stored |
| `sex` | str(1) | N | | CHECK `sex` in (`F`,`M`,`O`) (05 1.3); API shows 02 `female|male|other` |
| `phone` | str(16) | N | | [PII] E.164; exact-match filter pt3 `phone` |
| `email` | str(254) | Y | | [PII] |
| `address_json` | json | Y | | [PII] `{line1, line2, city, state, postal_code}` |
| `preferred_channel` | str(5) | N | `SMS` | CHECK `preferred_channel` in (`SMS`,`EMAIL`) |
| `preferred_language` | str(5) | N | `en` | ISO 639-1; 05 calls it `language` |
| `emergency_contacts_json` | json | N | `[]` | [PII] list of {name, relation, phone}, max 3 (service-level check) |
| `dup_key` | str(200) | N | | `name_key + "|" + date_of_birth.isoformat() + "|" + phone_key` where `phone_key` = digits of `phone`, last 10 (05 4.2); NOT unique (twins, `force_create`) |
| `status` | str(8) | N | `active` | CHECK `status` in (`active`,`inactive`) |
| `consent_data_processing` | bool | N | | must be true at insert (422 `RULE_VIOLATION` `consent_required`); may only be set true afterwards (pt7) |
| `consent_notifications` | bool | N | true | pt1/pt7; read as `notifications_consent` by pt8 |
| `consent_ai_assistance` | bool | N | true | orchestrator blocks role `patient` when false (02 11) |
| `consent_preference_storage` | bool | N | false | orchestrator reads before writing a preference (R11) |
| `consent_updated_at` | ts | N | | |
| `consent_updated_by_sub` | str(64) | N | | |
| `created_by_sub` | str(64) | N | | |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |

Indexes: `ix_patients_dup_key (dup_key)`, `ix_patients_phone (phone)`, `ix_patients_name_key (name_key)`, `ix_patients_dob (date_of_birth)`. Populated by pt1/pt5/pt7; `PatientRegistered.data` = `{patient_id, payer_type, consent_recorded}` where `payer_type` = `insured` when a `patient_insurance` row was created in the same request, else `self`, `consent_recorded` = `consent_data_processing`.

### 3.2 `patient_insurance` (pt1 `insurance`, pt9 read, pt10 write; read by billing via R4)

One row per patient (a PUT replaces it). Fields follow the `insurance` view of 05 1.3.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `patient_id` | id | N | | PK and FK `patients.patient_id` |
| `insurer` | str(80) | N | | [PII]; 02 `provider` |
| `policy_id` | str(40) | N | | [PII], field-encryption candidate (0.6); synthetic `POL-<8 digits>`; 02 `policy_number` |
| `member_id` | str(40) | Y | | [PII], field-encryption candidate; 02 `member_id` |
| `valid_from` | date | Y | | 05 POLICY_EXPIRED rule; local calendar date |
| `valid_to` | date | Y | | |
| `sum_insured_minor` | minor | Y | | 05 `AMOUNT_ABOVE_SUM_INSURED`; INR minor units |
| `status` | str(10) | N | `ACTIVE` | CHECK `status` in (`ACTIVE`,`INACTIVE`); 05 POLICY_INACTIVE |
| `updated_at` | ts | N | | |
| `updated_by_sub` | str(64) | N | | |

CHECK `validity`: `valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from`. The mock insurer rule of 02 (policy_number starting `REJ`) is superseded by 05 4.10 (policy missing/inactive/expired).

## 4. Doctor and Staff service (database `doctor_staff`, role `doctor_staff_app`)

Owns departments, doctors, availability, slots. Publishes nothing; consumes the four appointment events to mirror `slots.status` (03 3.2 rows 5).

### 4.1 `departments` (ds1-ds3)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `department_id` | id | N | | PK `DEP-...` |
| `code` | str(10) | N | | UNIQUE; `GENMED`,`DERM`,`CARD`,`ORTHO`,`PAED`,`ENT`,`GYN`,`EMER` (05 7.2); metric dimension `department` and `CONS-<code>` tariff suffix; immutable after create |
| `name` | str(100) | N | | UNIQUE (409 `DB_CONFLICT` on duplicate, ds2/ds3) |
| `description` | str(500) | Y | | |
| `active` | bool | N | true | |
| `created_at` | ts | N | | |

### 4.2 `doctors` (ds4-ds10)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `doctor_id` | id | N | | PK `D-...` |
| `user_sub` | id | Y | | UNIQUE (409 when bound twice, ds6); id of the identity user; NO FK |
| `full_name` | str(120) | N | | directory data (PUBLIC per 05 2.1) |
| `department_id` | id | N | | FK `departments.department_id` |
| `specialty` | str(100) | N | | |
| `slot_minutes` | int | N | 30 | CHECK `slot_minutes` BETWEEN 10 AND 60 (05 `SLOT_MINUTES` constant is 30; seed uses 30) |
| `email` | str(254) | Y | | [PII] staff contact; returned only to AD/RC (ds4) and via ds7 |
| `phone` | str(16) | Y | | [PII] staff contact |
| `active` | bool | N | true | |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |

Index `ix_doctors_department (department_id, active)`.

### 4.3 `doctor_availability` (ds9 read, ds10 replace-all)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `doctor_id` | id | N | | FK `doctors.doctor_id` ON DELETE CASCADE |
| `weekday` | int | N | | CHECK 0..6 (Mon=0) |
| `start_local` | str(5) | N | | `HH:MM` in `HOSPITAL_TZ`, on a 30-minute boundary |
| `end_local` | str(5) | N | | CHECK `window`: `start_local < end_local` |

UNIQUE `(doctor_id, weekday, start_local)`. Non-overlap is checked in the service (422 `RULE_VIOLATION`).

### 4.4 `slots` (ds11-ds17; mirror updates from consumers)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `slot_id` | id | N | | PK `SL-...` |
| `doctor_id` | id | N | | FK `doctors.doctor_id` |
| `start_at` | ts | N | | UTC instant (API `start`) |
| `end_at` | ts | N | | CHECK `range`: `end_at > start_at` (API `end`) |
| `status` | str(8) | N | `FREE` | CHECK `status` in (`FREE`,`BOOKED`,`BLOCKED`) (05 3.0) |
| `block_reason` | str(200) | Y | | ds16; set only when `BLOCKED` |
| `last_event_at` | ts | Y | | `occurred_at` of the last applied appointment event; events older than this are ignored (`event.stale`, 03 1.4) |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |

UNIQUE `uq_slots_doctor_start (doctor_id, start_at)` (idempotent generation; 409 on overlap/duplicate in ds12). Indexes: `ix_slots_search (status, start_at)`, `ix_slots_doctor_start (doctor_id, start_at)`. Mirror rules (the authoritative double-booking guard is `slot_claims` in appointment, 05 4.1): `AppointmentBooked`/`Rescheduled` -> `slot_id` `BOOKED`, previous slot `FREE`; `AppointmentCancelled` -> `FREE`; `AppointmentNoShow` -> status stays `BOOKED`, only `last_event_at` updated (05 3.2: the claim is kept). A mirror event for an unknown `slot_id` inserts the row from the event (`doctor_id`, `slot_start`, `slot_end`).

## 5. Appointment service (database `appointment`, role `appointment_app`)

Owns appointments, the double-booking lock, waiting list. Publishes the five appointment events; consumes nothing.

### 5.1 `appointments` (ap2-ap10, ap15; walk-in ap8)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `appointment_id` | id | N | | PK `A-...` |
| `patient_id` | id | N | | NO FK (patient DB); never validated by this service (05 4.1 guard 3) |
| `doctor_id` | id | N | | doctor_staff id; from the slot (scheduled) or request (walk-in) |
| `department_id` | id | N | | |
| `department_code` | str(10) | N | | copy of the department `code` returned with the slot; event field `department_code`, metric dimension `department` |
| `slot_id` | id | Y | | NULL for `WALK_IN` |
| `slot_start` | ts | Y | | NULL for walk-in; `slot_end = slot_start + 30 min` (`SLOT_MINUTES`) is stored too |
| `slot_end` | ts | Y | | |
| `kind` | str(10) | N | `SCHEDULED` | CHECK `kind` in (`SCHEDULED`,`WALK_IN`); API `type` |
| `status` | str(16) | N | `BOOKED` | CHECK `status` in (`BOOKED`,`CHECKED_IN`,`IN_CONSULTATION`,`COMPLETED`,`CANCELLED`,`NO_SHOW`) |
| `channel` | str(10) | N | | CHECK `channel` in (`agent`,`portal`,`reception`); rule 05 4.1 step 6 (API 02 `patient` = `portal`) |
| `reason` | str(200) | Y | | [PHI] free text of the requester (ap2 `reason`); never in events/telemetry |
| `checked_in_at` | ts | Y | | ap7/ap8; event `PatientCheckedIn.checked_in_at` |
| `consultation_started_at` | ts | Y | | ap9; wait = this - `checked_in_at` (05 4.5) |
| `completed_at` | ts | Y | | ap10 |
| `cancelled_at` | ts | Y | | ap6 |
| `cancel_reason_code` | str(20) | Y | | CHECK in (`PATIENT_REQUEST`,`DOCTOR_UNAVAILABLE`,`SLOT_CONFLICT`,`OTHER`); event `reason_code` (05 lists the first, second and `OTHER`; `SLOT_CONFLICT` comes from 03 and is added) |
| `cancel_reason` | str(200) | Y | | [PHI] free text of ap6 `reason`; never in events |
| `cancelled_by_role` | str(20) | Y | | event `cancelled_by_role` (patient, receptionist, administrator, system) |
| `reschedule_count` | int | N | 0 | CHECK >= 0; limit `RESCHEDULE_MAX` (3) enforced in the service (422 `reschedule_limit`) |
| `version` | int | N | 1 | +1 on every state change; ap5 optimistic `version?`; event `data.appointment_version` |
| `created_by_sub` | str(64) | N | | |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |

Constraints: CHECK `kind_slot`: `(kind='SCHEDULED' AND slot_id IS NOT NULL AND slot_start IS NOT NULL AND slot_end IS NOT NULL) OR kind='WALK_IN'`. Partial UNIQUE `uq_appointments_patient_slot (patient_id, slot_start)` WHERE `status='BOOKED'` (05 4.1 guard 4 backstop: a patient cannot hold two `BOOKED` appointments at one instant). Indexes: `ix_appointments_patient (patient_id, slot_start)`, `ix_appointments_doctor (doctor_id, slot_start)`, `ix_appointments_noshow (status, slot_end)` (no-show scan, 05 4.4), `ix_appointments_dept (department_id, status, slot_start)`.

### 5.2 `slot_claims` (the double-booking lock, 05 4.1 guard 5, T1/TST-001)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `doctor_id` | id | N | | |
| `slot_start` | ts | N | | |
| `slot_id` | id | N | | |
| `appointment_id` | id | N | | FK `appointments.appointment_id` |
| `claimed_at` | ts | N | | |

PK `(doctor_id, slot_start)` (this IS the unique constraint of spec Phase 5 step 4; a violation -> rollback, 409 `DB_CONFLICT` `details.rule=slot_taken`); UNIQUE `uq_slot_claims_slot (slot_id)`. Inserted in the booking transaction together with the appointment; deleted when the appointment is `CANCELLED` or rescheduled away; kept for `CHECKED_IN`, `IN_CONSULTATION`, `COMPLETED`, `NO_SHOW`. Exactly 1 of 20 parallel bookings of one slot inserts a claim.

### 5.3 `waiting_list` (ap11-ap13, ap15, ap16; offers made in the cancel/reschedule transaction, 05 3.3)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `waiting_id` | id | N | | PK `WL-...` |
| `patient_id` | id | N | | |
| `department_id` | id | N | | |
| `doctor_id` | id | Y | | preferred doctor |
| `earliest_date` | date | N | | local date; API `from_date` |
| `latest_date` | date | N | | local date; API `to_date`; CHECK `window`: `latest_date >= earliest_date` (<= 30 days in the service) |
| `status` | str(10) | N | `WAITING` | CHECK `status` in (`WAITING`,`OFFERED`,`BOOKED`,`DECLINED`,`EXPIRED`,`REMOVED`); `DECLINED` is added for ap16 (05 3.0 lacks it) |
| `offers_made` | int | N | 0 | CHECK 0..3 (05 3.3) |
| `offered_slot_id` | id | Y | | set while `OFFERED` |
| `offered_slot_start` | ts | Y | | to test "slot still in the future" |
| `offered_at` | ts | Y | | |
| `offer_expires_at` | ts | Y | | `offered_at + WAITLIST_OFFER_MIN` (30) |
| `created_at` | ts | N | | oldest first |
| `updated_at` | ts | N | | |

Partial UNIQUE `uq_waiting_patient_dept (patient_id, department_id)` WHERE `status IN ('WAITING','OFFERED')` (05 3.3 guard). Index `ix_waiting_match (department_id, status, created_at)`. The offer is carried in `AppointmentCancelled`/`AppointmentRescheduled` `data.waitlist_offer` (05 9 addition to 03); no other event.

## 6. EMR service (database `emr`, role `emr_app`)

Owns the clinical record. Publishes `LabOrdered`, `PrescriptionIssued`, `EncounterClosed`. Consumes `PatientRegistered`, `PatientCheckedIn`, `PatientAdmitted`, `PatientDischarged`, `AdmissionCancelled`, `LabResultReady`, `MedicationDispensed`. All data here is [PHI] unless noted; every endpoint is audited.

### 6.1 `patients_chart` (consumer of `PatientRegistered`, 03 2.1)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `patient_id` | id | N | | PK; NO FK; create-if-absent |
| `source_event_id` | uuid | N | | |
| `created_at` | ts | N | | |

### 6.2 `encounters` (em1-em4, em20; consumers of `PatientCheckedIn`, `PatientAdmitted`, `AdmissionCancelled`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `encounter_id` | id | N | | PK `E-...` |
| `patient_id` | id | N | | |
| `doctor_id` | id | Y | | JWT `doctor_id` at em1; from the event at check-in; NULL for an IPD encounter opened by `PatientAdmitted` (carries only `admitting_doctor_id`, optional) |
| `appointment_id` | id | Y | | UNIQUE (idempotent on check-in, 03 2.6); NULL for admission encounters |
| `admission_id` | id | Y | | |
| `department_code` | str(10) | Y | | from `PatientCheckedIn.data.department_code` (addition to 03, section 17); used to choose `CONS-<code>` at close |
| `type` | str(3) | N | `OPD` | CHECK `type` in (`OPD`,`IPD`) (05 3.0; 02 `emergency` is not stored) |
| `status` | str(10) | N | `OPEN` | CHECK `status` in (`OPEN`,`CLOSED`,`CANCELLED`) |
| `chief_complaint` | str(500) | Y | | [PHI] em1 |
| `checked_in_at` | ts | Y | | from `PatientCheckedIn` |
| `opened_at` | ts | N | | |
| `closed_at` | ts | Y | | em20 |
| `summary_draft_id` | id | Y | | em20 `summary_draft_id` (approved draft linked at close) |
| `created_by_sub` | str(64) | N | | `svc:emr-service` when opened by a consumer |

Constraints: UNIQUE(`appointment_id`); partial UNIQUE `uq_encounters_open_ipd (admission_id)` WHERE `type='IPD' AND status='OPEN'` (05 3.4). Indexes: `ix_encounters_patient (patient_id, opened_at)`, `ix_encounters_doctor (doctor_id, status)`.

### 6.3 `encounter_services` (billable lines of an encounter; written at em20, emitted in `EncounterClosed.data.services`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `encounter_id` | id | N | | FK `encounters.encounter_id` |
| `service_code` | str(40) | N | | tariff code (`CONS-<department_code>` added automatically for OPD; `PROC-*` from the optional `procedures` of the close request, addition to 02) |
| `quantity` | int | N | 1 | CHECK >= 1 |

UNIQUE `(encounter_id, service_code)`.

### 6.4 `vitals` (em5, em6)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `vitals_id` | id | N | | PK `VT-...` |
| `encounter_id` | id | N | | FK |
| `patient_id` | id | N | | |
| `temperature_c` | float | N | | CHECK 30..45 |
| `pulse_bpm` | int | N | | CHECK 20..250 (05 SCN-002 calls it `heart_rate`; column and API field are `pulse_bpm`) |
| `systolic_bp` | int | N | | CHECK 40..300 |
| `diastolic_bp` | int | N | | CHECK 20..200 |
| `spo2_pct` | int | N | | CHECK 50..100 |
| `respiratory_rate` | int | N | | CHECK 4..80 |
| `weight_kg` | float | Y | | |
| `height_cm` | float | Y | | |
| `recorded_by_sub` | str(64) | N | | |
| `recorded_at` | ts | N | | |

Index `ix_vitals_patient (patient_id, recorded_at)` (em6 newest first).

### 6.5 `notes` (em7-em9; one row per version, history is immutable)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `note_id` | id | N | | `N-...`, shared by all versions |
| `version` | int | N | 1 | 1 = original; amend inserts max+1 |
| `encounter_id` | id | N | | FK `encounters.encounter_id` |
| `kind` | str(12) | N | | CHECK `kind` in (`progress`,`assessment`,`plan`,`nursing`,`triage`) |
| `text` | text | N | | [PHI] max 2000 (em7), never in events/telemetry |
| `author_sub` | str(64) | N | | |
| `author_role` | str(20) | N | | |
| `ai_generated` | bool | N | false | true when `X-Via-Agent` present |
| `created_at` | ts | N | | |
| `amends_version` | int | Y | | |
| `amend_reason` | str(200) | Y | | required for versions > 1 |

PK `(note_id, version)`; index `ix_notes_encounter (encounter_id, created_at)`. "Current note" = highest `version` per `note_id`.

### 6.6 `diagnoses` (em10; source of `EncounterClosed.data.diagnosis_codes`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `diagnosis_id` | id | N | | PK `DG-...` |
| `encounter_id` | id | N | | FK |
| `patient_id` | id | N | | |
| `code` | str(10) | N | | ICD-10 shaped (`^[A-TV-Z][0-9][0-9AB](\.[0-9A-TV-Z]{1,4})?$` checked in the service) |
| `label` | str(200) | N | | |
| `type` | str(9) | N | `primary` | CHECK in (`primary`,`secondary`) |
| `recorded_by_sub` | str(64) | N | | |
| `recorded_at` | ts | N | | |

Index `ix_diagnoses_encounter (encounter_id)`. Close guard: at least one row (422 `RULE_VIOLATION`).

### 6.7 `allergies` (em11-em13; `allergy_alert` and `allergy_classes` of `PrescriptionIssued`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `allergy_id` | id | N | | PK `AL-...` |
| `patient_id` | id | N | | |
| `substance` | str(100) | N | | |
| `allergy_class` | str(24) | Y | | CHECK in (`PENICILLIN`,`CEPHALOSPORIN`,`SULFA`,`NSAID`) or NULL (05 7.2); API field `drug_class` |
| `reaction` | str(200) | N | | |
| `severity` | str(8) | N | | CHECK in (`MILD`,`MODERATE`,`SEVERE`) (05 fixture `SEVERE`) |
| `status` | str(8) | N | `active` | CHECK in (`active`,`inactive`) |
| `recorded_by_sub` | str(64) | N | | |
| `recorded_at` | ts | N | | |
| `updated_at` | ts | N | | |

Index `ix_allergies_patient (patient_id, status)`.

### 6.8 `lab_orders` (clinical side; em14, em15; consumer of `LabResultReady` marks `RESULTED`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `order_id` | id | N | | PK `LO-...` (same id in Lab) |
| `encounter_id` | id | N | | FK `encounters.encounter_id` |
| `patient_id` | id | N | | |
| `doctor_id` | id | N | | ordering doctor |
| `tests_json` | json | N | | list of `test_code` (1..10, unique) |
| `priority` | str(8) | N | `routine` | CHECK in (`routine`,`urgent`,`stat`) |
| `status` | str(10) | N | `ORDERED` | CHECK in (`ORDERED`,`RESULTED`) (subset of the lab enum, 05 3.0) |
| `ordered_at` | ts | N | | = `LabOrdered.occurred_at` |
| `resulted_at` | ts | Y | | |

Index `ix_lab_orders_patient (patient_id, ordered_at)`, `ix_lab_orders_encounter (encounter_id)`.

### 6.9 `test_catalogue` (reference data for em14 validation "known test code"; loaded by revision `0002_reference_data` from `migrations/reference/lab_tests.json`, section 15.2)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `test_code` | str(16) | N | | PK |
| `name` | str(100) | N | | |
| `test_group` | str(12) | N | | CHECK in (`hematology`,`biochemistry`,`lipids`,`thyroid`,`coagulation`,`other`) |
| `active` | bool | N | true | |

### 6.10 `result_copies` (consumer of `LabResultReady` via R5; em16)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `result_ref` | id | N | | PK `RS-...` (lab's `result_ref`); upsert key |
| `order_id` | id | N | | UNIQUE; FK `lab_orders.order_id` is NOT used (the order may not be known yet: event is transient-retried, 05 4.9) |
| `encounter_id` | id | N | | |
| `patient_id` | id | N | | |
| `abnormal` | bool | N | | |
| `critical` | bool | N | | |
| `results_json` | json | N | | [PHI] list of `{test_code, value, unit, ref_low, ref_high, flag}`; `flag` in the 05 `result.flag` enum |
| `resulted_at` | ts | N | | `LabResultReady.entered_at` |
| `stored_at` | ts | N | | commit time of the copy (SLI of 03 5.5 = `stored_at - occurred_at`) |

### 6.11 `prescriptions` and `prescription_items` (em17-em19; `MedicationDispensed` consumer sets `DISPENSED`)

`prescriptions`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `prescription_id` | id | N | | PK `RX-...` (same id in Pharmacy) |
| `encounter_id` | id | N | | FK `encounters.encounter_id` |
| `patient_id` | id | N | | |
| `doctor_id` | id | N | | |
| `status` | str(10) | N | `ISSUED` | CHECK in (`ISSUED`,`DISPENSED`,`CANCELLED`) (05 `emr_prescription.status`) |
| `issued_at` | ts | N | | |
| `dispensed_at` | ts | Y | | set when `MedicationDispensed.complete=true`; partial dispenses do not exist (ph4 dispenses in full), so 03's `prescription_status` table is replaced by these two columns |

`prescription_items`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `prescription_id` | id | N | | FK `prescriptions.prescription_id` |
| `line_no` | int | N | | UNIQUE with `prescription_id`; 1..10 |
| `drug_id` | id | N | | pharmacy id; NO FK |
| `drug_name` | str(120) | N | | client-supplied (em17) |
| `dose_mg` | float | N | | CHECK > 0 |
| `frequency_per_day` | int | N | | CHECK 1..8 |
| `days` | int | N | | CHECK 1..90 |
| `quantity` | int | N | | CHECK > 0 |

Index `ix_prescriptions_patient (patient_id, issued_at)`. `PrescriptionIssued.data.allergy_classes` = distinct `allergy_class` of the patient's `active` allergies; `current_medication_drug_ids` = `drug_id` of items of the patient's other prescriptions with status `ISSUED` or `DISPENSED` and `issued_at + days >= now` (05 4.8 inputs, 05 9 addition to 03).

### 6.12 `summary_drafts` (em21-em23; 05 3.5)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `draft_id` | id | N | | PK `DRF-...` |
| `encounter_id` | id | N | | FK |
| `kind` | str(20) | N | | CHECK in (`encounter_summary`,`discharge_summary`) |
| `status` | str(12) | N | `DRAFT` | CHECK in (`DRAFT`,`APPROVED`,`REJECTED`,`SUPERSEDED`) |
| `revision` | int | N | 1 | +1 on a doctor edit |
| `text` | text | N | | [PHI] max 8000; replaced by `edited_text` at approval |
| `original_text` | text | Y | | [PHI] AI text kept when the doctor edits (em23) |
| `statements_json` | json | N | `[]` | [PHI] list of `{text, source_refs:[{type,id}]}`; every statement needs `source_refs` (guardrail `ungrounded`) |
| `ai_generated` | bool | N | true | CHECK `ai_generated` = true (every draft is AI generated; doctor-authored text goes in `notes`) |
| `via` | str(24) | Y | | agent key |
| `created_by_sub` | str(64) | N | | |
| `created_at` | ts | N | | |
| `approved_by_sub` | str(64) | Y | | |
| `approved_at` | ts | Y | | |

Partial UNIQUE `uq_drafts_one_open (encounter_id, kind)` WHERE `status='DRAFT'` (saving a newer draft marks the previous `DRAFT` as `SUPERSEDED` first, 05 3.5). Index `ix_drafts_encounter (encounter_id, kind, created_at)`.

### 6.13 `admission_links` (consumer of `PatientAdmitted`, `PatientDischarged`, `AdmissionCancelled`; 03 8)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `admission_id` | id | N | | PK; create-if-absent |
| `patient_id` | id | N | | |
| `status` | str(10) | N | `ADMITTED` | CHECK in (`ADMITTED`,`DISCHARGED`,`CANCELLED`) |
| `admitted_at` | ts | Y | | NULL for a tombstone created by an early `AdmissionCancelled` |
| `discharged_at` | ts | Y | | |
| `encounter_id` | id | Y | | the IPD encounter opened for it |
| `last_event_at` | ts | N | | newest applied `occurred_at`; older events ignored (a late `PatientAdmitted` never reopens a `CANCELLED`/`DISCHARGED` link) |

## 7. Lab service (database `lab`, role `lab_app`)

Owns lab orders, samples, results, reference ranges, critical alerts. Publishes `LabResultReady`, `CriticalLabValueDetected`, `CriticalLabValueOverdue`; consumes `LabOrdered`. Results are [PHI].

### 7.1 `reference_ranges` (lb8-lb10; loaded by `0002_reference_data` from `lab_tests.json`; 40 rows, 05 4.6)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `test_code` | str(16) | N | | PK |
| `name` | str(100) | N | | |
| `test_group` | str(12) | N | | CHECK in (`hematology`,`biochemistry`,`lipids`,`thyroid`,`coagulation`,`other`); metric dimension `test_group` |
| `unit` | str(20) | N | | |
| `specimen` | str(20) | N | `blood` | 02 `specimen` |
| `ref_low` | float | Y | | NULL = no limit |
| `ref_high` | float | Y | | |
| `critical_low` | float | Y | | |
| `critical_high` | float | Y | | |
| `updated_at` | ts | N | | |
| `updated_by_sub` | str(64) | Y | | NULL for seeded rows |

CHECK `order`: `critical_low <= ref_low`, `ref_low <= ref_high`, `ref_high <= critical_high` (each comparison only when both sides are not NULL; NULL makes the CHECK pass on both engines).

### 7.2 `lab_orders` (consumer of `LabOrdered`; lb1-lb3)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `order_id` | id | N | | PK = `LabOrdered.order_id` (create-if-absent) |
| `patient_id` | id | N | | |
| `encounter_id` | id | N | | |
| `admission_id` | id | Y | | from the event (05 4.12 addition) |
| `doctor_id` | id | N | | ordering doctor = critical alert recipient |
| `tests_json` | json | N | | list of `test_code` |
| `test_group` | str(12) | N | | the common group of the tests or `mixed` (CHECK adds `mixed`); dimension of `sh.lab.turnaround_ms` |
| `priority` | str(8) | N | | CHECK in (`routine`,`urgent`,`stat`); lb1 sorts stat first |
| `status` | str(18) | N | `ORDERED` | CHECK in (`ORDERED`,`SAMPLE_COLLECTED`,`RESULTED`,`CANCELLED`) |
| `ordered_at` | ts | N | | = `LabOrdered.occurred_at`; start of turnaround |
| `resulted_at` | ts | Y | | |
| `source_event_id` | uuid | N | | |

Indexes: `ix_lab_orders_queue (status, priority, ordered_at)`, `ix_lab_orders_patient (patient_id)`, `ix_lab_orders_doctor (doctor_id, ordered_at)`.

### 7.3 `samples` (lb3; rejection path 05 3.6)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `sample_id` | id | N | | PK `SMP-...` |
| `order_id` | id | N | | FK `lab_orders.order_id` |
| `sample_type` | str(8) | N | | CHECK in (`blood`,`urine`,`swab`,`other`) |
| `status` | str(10) | N | `COLLECTED` | CHECK in (`COLLECTED`,`REJECTED`) |
| `collected_at` | ts | N | | lb3 `collected_at` (default now) |
| `collected_by_sub` | str(64) | N | | |
| `rejected_reason` | str(200) | Y | | needs `POST /v1/lab/orders/{id}/sample/reject` (addition to 02, section 17) |
| `rejected_at` | ts | Y | | |

Partial UNIQUE `uq_samples_active (order_id)` WHERE `status='COLLECTED'`. Order `sample_id` in the API = the active sample.

### 7.4 `lab_result_sets` (lb4 write, lb5 read, lb6 draft, lb7 release; one per order)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `result_ref` | id | N | | PK `RS-...`; `LabResultReady.data.result_ref` |
| `order_id` | id | N | | UNIQUE; FK `lab_orders.order_id` |
| `patient_id` | id | N | | |
| `doctor_id` | id | N | | |
| `resulted_at` | ts | N | | commit time = `entered_at` of the event |
| `entered_by_sub` | str(64) | N | | lab technician |
| `turnaround_ms` | int | N | | `resulted_at - lab_orders.ordered_at` (05 4.6); metric `sh.lab.turnaround_ms` |
| `abnormal` | bool | N | | any line `abnormal` |
| `critical` | bool | N | | any critical line |
| `release_status` | str(20) | N | `NOT_RELEASED` | CHECK in (`NOT_RELEASED`,`EXPLANATION_DRAFTED`,`RELEASED`) (05 3.0 `result.release_status`) |
| `explanation_text` | text | Y | | [PHI] max 4000; draft text (lb6) then final text (lb7) |
| `explanation_sources_json` | json | Y | | `[{title,url}]` of lb6 `sources` (05 5.7 grounding) |
| `explanation_via` | str(24) | Y | | agent key |
| `explanation_drafted_at` | ts | Y | | |
| `released_by_sub` | str(64) | Y | | lb7 |
| `released_at` | ts | Y | | |

CHECK `released`: `release_status <> 'RELEASED' OR (released_by_sub IS NOT NULL AND released_at IS NOT NULL)`. A patient sees values only when `release_status='RELEASED'` (05 1.3).

### 7.5 `lab_results` (result lines; lb4/lb5)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `result_ref` | id | N | | FK `lab_result_sets.result_ref` |
| `order_id` | id | N | | |
| `test_code` | str(16) | N | | FK `reference_ranges.test_code` |
| `value` | float | N | | [PHI]; finite, >= 0 (422 otherwise) |
| `unit` | str(20) | N | | snapshot |
| `ref_low`,`ref_high`,`critical_low`,`critical_high` | float | Y | | snapshots of the range used at entry (later `lb10` edits do not change history) |
| `flag` | str(13) | N | | CHECK in (`NORMAL`,`LOW`,`HIGH`,`CRITICAL_LOW`,`CRITICAL_HIGH`) (05 4.6 function) |
| `abnormal` | bool | N | | `flag <> 'NORMAL'` |

UNIQUE `(order_id, test_code)`; index `ix_lab_results_ref (result_ref)`.

### 7.6 `critical_alerts` (D20, 05 4.7; lb11, lb12; scheduler loop)

One row per order that has any critical line (05 4.7 step 1: UNIQUE `order_id`; one `alert_id`, one notification key `critical-<alert_id>`).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `alert_id` | id | N | | PK `CA-...` |
| `order_id` | id | N | | UNIQUE; FK `lab_orders.order_id` |
| `result_ref` | id | N | | |
| `patient_id` | id | N | | |
| `encounter_id` | id | N | | |
| `doctor_id` | id | N | | recipient |
| `critical_json` | json | N | | `[{test_code, flag}]` (flag `CRITICAL_LOW`/`CRITICAL_HIGH`), NO values; API `test_code`/`flag` = first element; `CriticalLabValueDetected.data.critical` |
| `detected_at` | ts | N | | commit time; start of the 60 s delivery SLI and the 10 min ack target |
| `status` | str(12) | N | `sent` | CHECK in (`sent`,`acknowledged`,`late`) |
| `late_at` | ts | Y | | set once by the scheduler loop (`CriticalLabValueOverdue`) |
| `acknowledged_at` | ts | Y | | lb12 |
| `acknowledged_by_sub` | str(64) | Y | | |
| `acknowledged_by_role` | str(20) | Y | | |
| `acknowledged_late` | bool | N | false | true when acked after `late_at` (05 4.7 step 4) |

Index `ix_critical_alerts_sweep (status, detected_at)`, `ix_critical_alerts_doctor (doctor_id, detected_at)`. API `ack_seconds` = `acknowledged_at - detected_at`; metric `sh.lab.critical_ack_ms` (07 X07).

## 8. Pharmacy service (database `pharmacy`, role `pharmacy_app`)

Owns drugs, interactions, stock, the verification queue, dispenses. Publishes `MedicationDispensed`, `StockBelowReorderLevel`; consumes `PrescriptionIssued`.

### 8.1 `drugs` (ph6, ph7; 60 rows loaded by `0002_reference_data` from `drugs.json`, 05 4.8/7.2)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `drug_id` | id | N | | PK `DRG-...` (ids are generated once when the reference file is produced and stored IN the file, so every environment and `EncounterClosed`-style references match) |
| `name` | str(120) | N | | UNIQUE |
| `form` | str(20) | N | | `tablet`,`capsule`,`syrup`,`injection`,`inhaler` |
| `strength` | str(40) | N | | display text |
| `category` | str(16) | N | | CHECK in (`analgesic`,`antibiotic`,`cardiovascular`,`antidiabetic`,`gastrointestinal`,`respiratory`,`other`); dimension `category` of `sh.pharmacy.stock_low`; API `drug_class` |
| `allergy_classes_json` | json | N | `[]` | subset of `PENICILLIN`,`CEPHALOSPORIN`,`SULFA`,`NSAID` |
| `unit` | str(20) | N | `unit` | stock unit (`tablet`, ...) |
| `unit_price_minor` | minor | N | | CHECK >= 0; `MedicationDispensed.items[].unit_price_minor` |
| `min_single_mg` | float | N | | API `dose_min_mg` |
| `max_single_mg` | float | N | | API `dose_max_mg` |
| `max_daily_mg` | float | N | | |
| `dose_source_id` | str(32) | N | | KB id (`kb-di-007`, `kb-di-008`) cited by `DOSE_HIGH`/`DOSE_LOW` |
| `active` | bool | N | true | |

### 8.2 `drug_interactions` (05 4.8; 20 rows)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `drug_a_id` | id | N | | FK `drugs.drug_id`; stored with `drug_a_id < drug_b_id` (CHECK `pair_order`) so the pair is unordered |
| `drug_b_id` | id | N | | FK |
| `severity` | str(8) | N | | CHECK in (`MAJOR`,`MODERATE`,`MINOR`) |
| `source_id` | str(32) | N | | KB id (`kb-di-001`..`kb-di-005`) |
| `code` | str(32) | N | | warning code, e.g. `WARFARIN_ASPIRIN` |

UNIQUE `(drug_a_id, drug_b_id)`.

### 8.3 `stock` and `stock_movements` (ph8-ph11, 05 4.8 `POST /stock/adjust`)

`stock` (one row per drug, loaded with the drugs file: `on_hand` 100..800, `reorder_level` 20..80):

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `drug_id` | id | N | | PK and FK `drugs.drug_id` |
| `on_hand` | int | N | | CHECK >= 0 (the dispense guard returns 409 `INSUFFICIENT_STOCK` before the DB check can fail) |
| `reorder_level` | int | N | | CHECK >= 0; ph11 |
| `updated_at` | ts | N | | |

`below_reorder` (API) = `on_hand <= reorder_level`, computed, with an index `ix_stock_low (on_hand, reorder_level)` for `GET /v1/stock?below_reorder=true`.

`stock_movements` (append-only history behind ph4, ph10 and `adjust`):

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `drug_id` | id | N | | FK `drugs.drug_id` |
| `delta` | int | N | | negative for dispense |
| `kind` | str(8) | N | | CHECK in (`RECEIVE`,`DISPENSE`,`ADJUST`) |
| `resulting_on_hand` | int | N | | |
| `batch_ref` | str(60) | Y | | ph10 `batch_ref` |
| `reason` | str(200) | Y | | `adjust` `reason` |
| `ref` | str(64) | Y | | `dispense_id` for `DISPENSE` |
| `actor_sub` | str(64) | N | | |
| `at` | ts | N | | |

Reorder alert (edge, 05 4.8): inside the transaction of a decrease, when `before > reorder_level AND after <= reorder_level` -> outbox `StockBelowReorderLevel {drug_id, category, current_stock (= after), reorder_level}`; no stored "armed" flag is needed (the comparison is edge-based on the two numbers).

### 8.4 `queue_items` and `queue_item_lines` (consumer of `PrescriptionIssued`; ph1-ph3; 05 3.7)

`queue_items`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `prescription_id` | id | N | | PK = EMR's `RX-...` (create-if-absent) |
| `patient_id` | id | N | | |
| `doctor_id` | id | N | | |
| `encounter_id` | id | N | | |
| `status` | str(14) | N | `QUEUED` | CHECK in (`QUEUED`,`IN_VERIFICATION`,`VERIFIED`,`OVERRIDDEN`,`REJECTED`,`DISPENSED`) (05 `queue.status`) |
| `allergy_classes_json` | json | N | `[]` | from the event (`PrescriptionIssued.allergy_classes`) |
| `current_medication_json` | json | N | `[]` | from the event (`current_medication_drug_ids`) |
| `warnings_json` | json | N | `[]` | deterministic list `{type, severity, drug_id, other_drug_id, code, source_id}` computed at creation, sorted MAJOR first (05 4.8); `type` in (`ALLERGY`,`INTERACTION`,`DOSE_HIGH`,`DOSE_LOW`,`STOCK`), `severity` in (`MAJOR`,`MODERATE`,`MINOR`) |
| `decision` | str(8) | Y | | CHECK in (`APPROVE`,`OVERRIDE`,`REJECT`) |
| `decision_reason` | text | Y | | 10..500 chars; required for OVERRIDE and REJECT (422 `override_reason_required`) |
| `warning_refs_json` | json | N | `[]` | ph3 `warning_refs` |
| `decided_by_sub` | str(64) | Y | | |
| `decided_by_role` | str(20) | Y | | |
| `decided_via` | str(24) | Y | | agent key when the call came through the orchestrator (R8) |
| `decided_at` | ts | Y | | |
| `issued_at` | ts | N | | = `PrescriptionIssued.occurred_at` |
| `received_at` | ts | N | | consumer commit time; ph1 sort |
| `source_event_id` | uuid | N | | |

CHECK `decided`: `decision IS NULL OR (decided_by_sub IS NOT NULL AND decided_at IS NOT NULL)`. Index `ix_queue_status (status, received_at)`, `ix_queue_patient (patient_id)`. Unknown `drug_id` in the event -> permanent error -> `failed_work`.

`queue_item_lines`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `prescription_id` | id | N | | FK `queue_items.prescription_id` |
| `line_no` | int | N | | UNIQUE with `prescription_id` |
| `drug_id` | id | N | | FK `drugs.drug_id` |
| `dose_mg` | float | N | | |
| `frequency_per_day` | int | N | | |
| `days` | int | N | | |
| `quantity` | int | N | | CHECK > 0 |

### 8.5 `dispenses` and `dispense_items` (ph4, ph5)

`dispenses`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `dispense_id` | id | N | | PK `DSP-...` |
| `prescription_id` | id | N | | UNIQUE (one full dispense per prescription: backstop against double dispense); FK `queue_items.prescription_id` |
| `patient_id` | id | N | | |
| `encounter_id` | id | N | | for `MedicationDispensed.encounter_id` |
| `dispensed_by_sub` | str(64) | N | | |
| `dispensed_at` | ts | N | | |

`dispense_items`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `dispense_id` | id | N | | FK `dispenses.dispense_id` |
| `drug_id` | id | N | | FK |
| `quantity` | int | N | | CHECK > 0 |
| `unit_price_minor` | minor | N | | snapshot of `drugs.unit_price_minor` (event field) |

`MedicationDispensed.complete` is always `true` (full dispense only).

## 9. Billing service (database `billing`, role `billing_app`)

Owns tariff, accounts, charges, invoices, payments, claims. Publishes `InvoiceGenerated`, `PaymentReceived`; consumes `PatientRegistered`, `EncounterClosed`, `LabResultReady`, `MedicationDispensed`, `PatientAdmitted`, `PatientDischarged`, `AdmissionCancelled`. All amounts are integer minor units (INR); API money strings are `minor/100` with 2 decimals.

### 9.1 `patient_accounts` (consumer of `PatientRegistered`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `patient_id` | id | N | | PK; create-if-absent |
| `payer_type` | str(7) | N | | CHECK in (`self`,`insured`); `InvoiceGenerated.payer_type` |
| `created_at` | ts | N | | |

### 9.2 `tariff` (bl1, bl2; 40 rows seeded through bl2, 05 4.10)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `tariff_code` | str(40) | N | | PK (`CONS-DERM`, `BED-ICU`, `LAB-HGB`, `LAB-GENERIC`, `PROC-ECG`) |
| `description` | str(200) | N | | |
| `category` | str(12) | N | | CHECK in (`CONSULTATION`,`LAB`,`PHARMACY`,`BED_DAY`,`PROCEDURE`) (= charge types, 05 3.0; 02 spells them consultation/lab/medicine/stay/procedure) |
| `unit_price_minor` | minor | N | | CHECK >= 0 |
| `active` | bool | N | true | |
| `updated_at` | ts | N | | |
| `updated_by_sub` | str(64) | N | | |

### 9.3 `accounts` (05 4.10 "account"; replaces 03's `ledgers`)

An account groups the charges of one encounter (OPD) or one admission (IPD). `account_id` = the `encounter_id` (OPD) or the `admission_id` (IPD); the two id spaces cannot collide (prefix `E` vs `ADM`). Created on first sight of the id, by any consumer (05 4.12).

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `account_id` | id | N | | PK |
| `account_type` | str(3) | N | | CHECK in (`opd`,`ipd`) |
| `patient_id` | id | N | | |
| `encounter_id` | id | Y | | set for `opd` |
| `admission_id` | id | Y | | set for `ipd` |
| `status` | str(6) | N | `OPEN` | CHECK in (`OPEN`,`CLOSED`,`VOID`); `VOID` also serves as the tombstone of an early `AdmissionCancelled` (03 2.17) |
| `admitted_at` | ts | Y | | from `PatientAdmitted` / `PatientDischarged` |
| `discharged_at` | ts | Y | | |
| `ward_type` | str(10) | Y | | CHECK in the 05 ward types (section 10.1), from `PatientDischarged` |
| `service_at` | ts | Y | | `EncounterClosed.closed_at` (opd) or `discharged_at` (ipd); local date drives `POLICY_EXPIRED` |
| `diagnosis_codes_json` | json | N | `[]` | [PHI] ICD codes unioned from `EncounterClosed.data.diagnosis_codes` (05 4.10 `CODING_*`) |
| `last_event_at` | ts | N | | order tolerance (03 REL-36) |
| `created_at` | ts | N | | |

CHECK `ids`: `(account_type='opd' AND encounter_id IS NOT NULL) OR (account_type='ipd' AND admission_id IS NOT NULL)`. Index `ix_accounts_patient (patient_id, status)`.

### 9.4 `charges` (bl3-bl5; event-built, 05 4.10)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `charge_id` | id | N | | PK `CH-...` |
| `account_id` | id | N | | FK `accounts.account_id` |
| `patient_id` | id | N | | |
| `encounter_id` | id | Y | | |
| `admission_id` | id | Y | | |
| `charge_type` | str(12) | N | | CHECK in (`CONSULTATION`,`LAB`,`PHARMACY`,`BED_DAY`,`PROCEDURE`) |
| `code` | str(64) | N | | tariff code, or `drug_id` for `PHARMACY` lines; 02 `tariff_code` |
| `description` | str(200) | N | | |
| `quantity` | int | N | | CHECK > 0 |
| `unit_price_minor` | minor | N | | tariff price, or the event item price for `PHARMACY` |
| `line_total_minor` | minor | N | | `quantity * unit_price_minor` (02 `amount`) |
| `tax_percent` | int | N | 0 | 5 for `PHARMACY`, else 0 |
| `line_tax_minor` | minor | N | | `(line_total * tax_percent + 50) // 100` |
| `status` | str(8) | N | `PENDING` | CHECK in (`PENDING`,`INVOICED`,`VOID`) |
| `source` | str(6) | N | | CHECK in (`event`,`manual`) |
| `source_event_id` | uuid | Y | | NULL for manual charges |
| `line_key` | str(64) | N | | service code / test code / `drug_id` / `bed_day` / `manual-<uuid>` (05 4.10) |
| `invoice_id` | id | Y | | set when `INVOICED` |
| `void_reason` | str(200) | Y | | bl5 |
| `created_by_sub` | str(64) | N | | |
| `created_at` | ts | N | | |

UNIQUE `uq_charges_event_line (source_event_id, line_key)` (idempotent re-delivery; NULL `source_event_id` rows never collide). Indexes: `ix_charges_account (account_id, status)`, `ix_charges_patient (patient_id, status)`, `ix_charges_invoice (invoice_id)`.

### 9.5 `invoices` and `invoice_lines` (bl6-bl9; auto-generated per 05 4.10)

`invoices`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `invoice_id` | id | N | | PK `INV-...` |
| `account_id` | id | N | | FK `accounts.account_id` |
| `patient_id` | id | N | | |
| `type` | str(3) | N | | CHECK in (`opd`,`ipd`) |
| `encounter_id` | id | Y | | |
| `admission_id` | id | Y | | |
| `origin` | str(6) | N | | CHECK in (`AUTO`,`MANUAL`) |
| `status` | str(14) | N | `DRAFT` | CHECK in (`DRAFT`,`ISSUED`,`PARTIALLY_PAID`,`PAID`,`VOID`) (DRAFT only inside the generating transaction or a manual flow with a discount, 05 3.8) |
| `currency` | str(3) | N | `INR` | |
| `subtotal_minor` | minor | N | | `sum(line_total)` |
| `tax_total_minor` | minor | N | | `sum(line_tax)` |
| `discount_percent` | int | N | 0 | CHECK 0..20 |
| `discount_minor` | minor | N | 0 | `(subtotal * discount_percent + 50) // 100` |
| `total_minor` | minor | N | | `subtotal + tax_total - discount` (`InvoiceGenerated.amount_minor`) |
| `paid_total_minor` | minor | N | 0 | CHECK `paid` : `paid_total_minor <= total_minor` (balance never negative); API `balance` = total - paid |
| `blob_name` | str(120) | Y | | `<invoice_id>.pdf` in container `INVOICE_CONTAINER`; NULL until written; `pdf_available` = not NULL |
| `issued_at` | ts | Y | | |
| `issued_by_sub` | str(64) | Y | | `svc:billing-service` for auto |
| `void_reason` | str(200) | Y | | |
| `voided_at` | ts | Y | | |
| `created_at` | ts | N | | |

Partial UNIQUE `uq_invoices_auto (account_id)` WHERE `origin='AUTO'` (exactly one auto invoice per encounter/admission even when `PatientDischarged`/`EncounterClosed` is delivered twice, REL-37; manual follow-up invoices for late charges are `MANUAL`). Indexes: `ix_invoices_patient (patient_id, issued_at)`, `ix_invoices_status (status)`.

`invoice_lines` (snapshot of the invoiced charges):

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `invoice_id` | id | N | | FK `invoices.invoice_id` |
| `line_no` | int | N | | UNIQUE with `invoice_id` |
| `charge_id` | id | N | | UNIQUE; FK `charges.charge_id` |
| `charge_type` | str(12) | N | | |
| `code` | str(64) | N | | |
| `description` | str(200) | N | | |
| `quantity` | int | N | | |
| `unit_price_minor` | minor | N | | |
| `line_total_minor` | minor | N | | |
| `tax_percent` | int | N | | |
| `line_tax_minor` | minor | N | | |

Invariants (tested, 05 4.10): `sum(line_total) = subtotal`, `sum(line_tax) = tax_total`, `total = subtotal + tax_total - discount`, `sum(payments) + balance = total`, PDF totals = API totals.

### 9.6 `payments` (bl10, bl11)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `payment_id` | id | N | | PK `PAY-...` |
| `invoice_id` | id | N | | FK `invoices.invoice_id` |
| `amount_minor` | minor | N | | CHECK > 0; <= balance in the service (422 `overpayment`) |
| `method` | str(9) | N | | CHECK in (`CASH`,`CARD`,`UPI`,`INSURANCE`) (03's `other` is not produced) |
| `status` | str(8) | N | `RECORDED` | CHECK in (`RECORDED`) |
| `reference` | str(80) | Y | | |
| `received_by_sub` | str(64) | N | | |
| `received_at` | ts | N | | |

Index `ix_payments_invoice (invoice_id)`.

### 9.7 `claims`, `claim_documents`, `pre_checks` (bl12-bl16; 05 3.9, 4.10)

`claims` (one per invoice, created by the first pre-check):

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `claim_id` | id | N | | PK `CL-...` |
| `invoice_id` | id | N | | UNIQUE; FK `invoices.invoice_id` |
| `patient_id` | id | N | | |
| `status` | str(18) | N | `DRAFT` | CHECK in (`DRAFT`,`PRECHECKED_OK`,`PRECHECKED_ISSUES`,`SUBMITTED`,`INSURER_APPROVED`,`INSURER_REJECTED`) |
| `precheck_count` | int | N | 0 | +1 per pre-check |
| `findings_json` | json | N | `[]` | latest findings `{rule_id, severity, message_code, detail}` sorted BLOCKER first (`severity` in `BLOCKER`,`WARNING`); the same list as the newest `pre_checks` row |
| `last_precheck_id` | id | Y | | FK `pre_checks.precheck_id` (added by migration after both tables exist) |
| `submitted_by_sub` | str(64) | Y | | |
| `submitted_at` | ts | Y | | |
| `insurer_reason_codes_json` | json | Y | | mock insurer reasons (05 4.10) |
| `approved_amount_minor` | minor | Y | | `min(total, sum_insured_minor)` when approved |
| `decided_at` | ts | Y | | |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |

`claim_documents` (metadata only, no bytes; claim is the parent, 05 wins over 02's invoice parent):

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `document_id` | id | N | | PK `CD-...` |
| `claim_id` | id | N | | FK `claims.claim_id` |
| `doc_type` | str(20) | N | | CHECK in (`ID_PROOF`,`INSURANCE_CARD`,`INVOICE_COPY`,`PRESCRIPTION`,`LAB_REPORT`,`DISCHARGE_SUMMARY`,`ADMISSION_NOTE`) (05 4.10); `INVOICE_COPY` is virtual-present when the invoice PDF exists, so it is normally not stored |
| `filename` | str(120) | N | | [PHI-adjacent] |
| `registered_by_sub` | str(64) | N | | |
| `registered_at` | ts | N | | |

UNIQUE `(claim_id, doc_type)`.

`pre_checks` (history; 02 `PreCheck`):

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `precheck_id` | id | N | | PK `PC-...` |
| `claim_id` | id | N | | FK |
| `invoice_id` | id | N | | |
| `patient_id` | id | N | | |
| `seq` | int | N | | 1..`precheck_count`; UNIQUE with `claim_id` |
| `result` | str(6) | N | | CHECK in (`OK`,`ISSUES`) (API `ready` / `issues_found`) |
| `findings_json` | json | N | | same shape as `claims.findings_json` |
| `checked_by_sub` | str(64) | N | | |
| `via` | str(24) | Y | | agent key |
| `checked_at` | ts | N | | |


## 10. Bed and Ward service (database `bed_ward`, role `bed_ward_app`)

Owns wards, beds, admissions, transfers. Publishes `PatientAdmitted`, `PatientDischarged`, `AdmissionCancelled`; consumes nothing. Occupancy is computed from `beds` (no stored counters); gauge `sh.beds.occupancy_ratio{ward}` is set on every change (05 4.11).

### 10.1 `wards` (bd1, bd2; 5 wards seeded through bd2)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `ward_id` | id | N | | PK `W-...` |
| `code` | str(10) | N | | UNIQUE; `GEN_A`,`GEN_B`,`ICU`,`PAED`,`PVT` (05 7.2); metric dimension `ward`; immutable |
| `name` | str(80) | N | | UNIQUE (409 `DB_CONFLICT`, bd2) |
| `ward_type` | str(10) | N | | CHECK in (`GENERAL`,`ICU`,`PAEDIATRIC`,`PRIVATE`) (05 3.0); drives tariff `BED-<ward_type>`; 02's `maternity`/`emergency` are not stored |
| `created_at` | ts | N | | |

`bed_count` (API) = count of beds of the ward.

### 10.2 `beds` (bd3-bd6)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `bed_id` | id | N | | PK `B-...` |
| `ward_id` | id | N | | FK `wards.ward_id` |
| `label` | str(20) | N | | `<ward code>-B01`..`B08` (05 7.2) |
| `status` | str(11) | N | `AVAILABLE` | CHECK in (`AVAILABLE`,`OCCUPIED`,`CLEANING`,`MAINTENANCE`) |
| `status_changed_at` | ts | N | | |
| `created_at` | ts | N | | |

UNIQUE `(ward_id, label)`. Index `ix_beds_ward (ward_id, status)`. Compare-and-set for admit/transfer-in: `UPDATE beds SET status='OCCUPIED' WHERE bed_id=:id AND status='AVAILABLE'` must touch 1 row, else 409 `BED_OCCUPIED` (05 3.10). API `Bed.admission_id` = the `ADMITTED` admission with this `bed_id` (join, omitted for role RC).

### 10.3 `admissions` (bd7-bd9, bd11, bd12)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `admission_id` | id | N | | PK `ADM-...`; saga correlation id is `c-adm-<admission_id>` (D43) |
| `patient_id` | id | N | | |
| `bed_id` | id | N | | FK `beds.bed_id`; the CURRENT bed |
| `ward_id` | id | N | | FK `wards.ward_id`; current ward |
| `ward_type` | str(10) | N | | CHECK as `wards.ward_type`; current ward type (event `ward_type`) |
| `encounter_id` | id | Y | | bd7 `encounter_id`; NO FK |
| `admitting_doctor_id` | id | Y | | NO FK |
| `status` | str(10) | N | `ADMITTED` | CHECK in (`ADMITTED`,`DISCHARGED`,`CANCELLED`) |
| `admitted_at` | ts | N | | |
| `discharged_at` | ts | Y | | |
| `discharge_type` | str(14) | Y | | CHECK in (`routine`,`against_advice`,`referred`) |
| `cancelled_at` | ts | Y | | |
| `cancel_reason` | str(200) | Y | | bd12 `reason` |
| `cancel_reason_code` | str(20) | Y | | CHECK in (`entered_in_error`,`patient_declined`,`other`); event `reason_code` (bd12 gets a `reason_code` field, section 17) |
| `created_by_sub` | str(64) | N | | |

Partial UNIQUE `uq_admissions_bed (bed_id)` WHERE `status='ADMITTED'` (one patient per bed, DB backstop of the compare-and-set); partial UNIQUE `uq_admissions_patient (patient_id)` WHERE `status='ADMITTED'` (one active admission per patient, else 409 `INVALID_STATE`). CHECK `closed`: `(status='DISCHARGED') = (discharged_at IS NOT NULL)`. Indexes: `ix_admissions_patient (patient_id, status)`, `ix_admissions_ward (ward_id, status)`.

### 10.4 `admission_transfers` (bd10; `Admission.transfers`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `admission_id` | id | N | | FK `admissions.admission_id` |
| `from_bed_id` | id | N | | |
| `from_ward_id` | id | N | | |
| `from_ward_type` | str(10) | N | | |
| `to_bed_id` | id | N | | |
| `to_ward_id` | id | N | | |
| `to_ward_type` | str(10) | N | | |
| `at` | ts | N | | |
| `reason` | str(200) | Y | | bd10 `reason` |
| `by_sub` | str(64) | N | | |

Index `ix_transfers_admission (admission_id, at)`. `PatientDischarged.data.stays[]` is built from `admitted_at`, the transfers in order and `discharged_at`; billing charges the stay with the single `ward_type` of the event (05 4.10).

## 11. Notification service (database `notification`, role `notification_app`)

Owns templates, notifications, reminders, mock delivery. Publishes nothing; consumes `PatientRegistered`, `Appointment*` (three), `LabResultReady`, `CriticalLabValueDetected`, `CriticalLabValueOverdue`, `StockBelowReorderLevel`, `PatientAdmitted`, `PatientDischarged`, `InvoiceGenerated`, `PaymentReceived`. Contact values are fetched at send time (R2/R3) and never stored.

### 11.1 `notification_templates` (nt5-nt7; loaded by `0002_reference_data` from `notification_templates.json`)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `template_code` | str(40) | N | | PK; list below |
| `channel` | str(5) | N | | CHECK in (`SMS`,`EMAIL`,`ANY`) |
| `subject` | str(200) | Y | | e-mail subject |
| `body` | text | N | | placeholders `{{name}}`; no clinical content |
| `placeholders_json` | json | N | | list of allowed placeholder names (nt7 422 on unknown) |
| `updated_at` | ts | N | | |
| `updated_by_sub` | str(64) | Y | | NULL for seeded rows |

Final template codes (18; the union of 02 10, 03 2 and 05 4.3, resolved to 02's spelling): `registration_welcome`, `appointment_confirmation` (05 `booking_confirmed`), `appointment_rescheduled`, `appointment_cancelled`, `waitlist_offer` (05), `reminder_24h`, `reminder_2h`, `critical_lab_alert`, `critical_lab_overdue`, `lab_result_ready` (03 `lab_result_ready_doctor`; sent to the ordering doctor only), `stock_below_reorder` (03 `stock_low_alert`), `admission_notice`, `discharge_notice`, `invoice_ready` (03 `invoice_notice`), `payment_receipt`, `bill_explanation`, `discharge_instructions`, `approval_expired`.

### 11.2 `notifications` (nt1-nt4; mock providers)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `notification_id` | id | N | | PK `NTF-...` |
| `idempotency_key` | str(128) | N | | UNIQUE (05 4.3: reminders `reminder-<appointment_id>-<kind>-<slot_start_epoch_s>`, critical `critical-<alert_id>`, overdue `critical-overdue-<alert_id>`, event-driven `evt-<event_id>-<template_code>`, chain `chain-<correlation_id>-<step>`, expiry `approval-expiry-<task_id>`, API callers the `Idempotency-Key` header) |
| `recipient_type` | str(8) | N | | CHECK in (`patient`,`doctor`,`role`) |
| `recipient_ref` | str(64) | N | | `patient_id`, `doctor_id` or role name (role targets go to mailbox `<role>@hospital.invalid`) |
| `patient_ref` | str(14) | Y | | for patient recipients; used in logs/audit (D39) |
| `channel` | str(5) | N | | CHECK in (`SMS`,`EMAIL`); resolved at send (preferred channel, fallback to the other, else `NO_CONTACT`) |
| `template_code` | str(40) | N | | FK `notification_templates.template_code` |
| `params_json` | json | N | `{}` | placeholder values (appointment local date/time, department name, doctor display name, ids for critical alerts); never diagnoses/insurance |
| `urgency` | str(6) | N | `normal` | CHECK in (`normal`,`urgent`) |
| `status` | str(9) | N | `QUEUED` | CHECK in (`QUEUED`,`SENT`,`DELIVERED`,`FAILED`,`CANCELLED`) (05 3.0 plus `CANCELLED` for 02's no-consent skip) |
| `attempts` | int | N | 0 | CHECK 0..`NOTIFY_MAX_ATTEMPTS` |
| `next_attempt_at` | ts | Y | | retry at +60 s then +300 s (05 4.3) |
| `skip_reason` | str(20) | Y | | `no_consent` |
| `last_error_code` | str(32) | Y | | `NO_CONTACT`, `DEP_UNAVAILABLE`, `PROVIDER_FAILED` |
| `related_type` | str(20) | Y | | `appointment`, `critical_alert`, `invoice`, ... |
| `related_id` | str(64) | Y | | e.g. `alert_id` (log `notification.delivered` carries it) |
| `rendered_subject` | str(200) | Y | | returned to AD only |
| `rendered_body` | text | Y | | [PHI-adjacent: may hold appointment time]; returned to AD only |
| `correlation_id` | str(64) | N | | |
| `created_at` | ts | N | | |
| `sent_at` | ts | Y | | |
| `delivered_at` | ts | Y | | evidence of the 60 s critical-delivery SLI |

Indexes: `ix_notifications_retry (status, next_attempt_at)`, `ix_notifications_related (related_type, related_id)`, `ix_notifications_recipient (recipient_type, recipient_ref, created_at)`, `ix_notifications_corr (correlation_id)`.

### 11.3 `scheduled_notifications` (D17, 05 4.3; nt8)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `appointment_id` | id | N | | |
| `patient_id` | id | N | | |
| `kind` | str(12) | N | | CHECK in (`reminder_24h`,`reminder_2h`) |
| `slot_start` | ts | N | | |
| `send_at` | ts | N | | `slot_start - offset`; created only when `send_at > event.occurred_at` (05 4.3) |
| `status` | str(9) | N | `pending` | CHECK in (`pending`,`sent`,`failed`,`cancelled`) |
| `attempts` | int | N | 0 | |
| `next_attempt_at` | ts | Y | | |
| `notification_id` | id | Y | | FK `notifications.notification_id` once sent |
| `last_error_code` | str(32) | Y | | |
| `source_event_id` | uuid | N | | |
| `created_at` | ts | N | | |

UNIQUE `uq_scheduled_key (appointment_id, kind, slot_start)`. Index `ix_scheduled_due (status, send_at)`. Loop picks due rows with `with_for_update(skip_locked=True)`.

### 11.4 `appointment_versions` (order tolerance of appointment events, 05 4.9)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `appointment_id` | id | N | | PK |
| `last_version` | int | N | | highest `data.appointment_version` applied; events with `version <= last_version` are ignored; a `Cancelled` before its `Booked` stores only this row |
| `last_status` | str(12) | N | | `booked`,`rescheduled`,`cancelled` |
| `updated_at` | ts | N | | |

## 12. Orchestrator database (`orchestrator`, role `orchestrator_app`; `agents/orchestrator/migrations/`)

Owns conversations, runs, approvals, preferences, the agent event inbox, token usage, briefs and the LangGraph checkpoints. It additionally has the five standard tables of section 1 (`audit_log` records chat/approval/brief calls per 02 11; `failed_work` receives expired approvals and dead-lettered agent events; `outbox` stays empty). Touches no other database.

### 12.1 `conversations` and `runs` (or1-or3)

`conversations`:

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `conversation_id` | id | N | | PK `CV-...` |
| `owner_sub` | str(64) | N | | only the owner may read it (or2) |
| `owner_role` | str(20) | N | | |
| `patient_id` | id | Y | | `context.patient_id` (role `patient`: JWT claim) |
| `status` | str(6) | N | `open` | CHECK in (`open`,`closed`) |
| `turn_count` | int | N | 0 | |
| `created_at` | ts | N | | |
| `updated_at` | ts | N | | |

`runs` (one per chat turn, per event-triggered run, per chain/brief run; metadata only, NO conversation text, D22):

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `run_id` | id | N | | PK `RUN-...`; also the LangGraph `thread_id` (D21) |
| `conversation_id` | id | Y | | FK `conversations.conversation_id`; NULL for event/scheduler runs |
| `turn` | int | Y | | 1-based turn within the conversation |
| `trigger` | str(11) | N | | CHECK in (`chat`,`event`,`chain`,`brief`,`surge_check`) |
| `agent` | str(20) | Y | | agent key |
| `skill` | str(30) | Y | | |
| `status` | str(16) | N | `RUNNING` | CHECK in (`RUNNING`,`COMPLETED`,`ESCALATED`,`PENDING_APPROVAL`,`BLOCKED`,`FAILED`) (05 3.0 plus `RUNNING` for async polling, or3); API lower-case 02 `awaiting_approval` = `PENDING_APPROVAL` |
| `owner_sub` | str(64) | N | | caller `sub` or `svc:orchestrator` |
| `owner_role` | str(20) | N | | |
| `patient_id` | id | Y | | |
| `pending_confirmation_json` | json | Y | | `{kind, summary, slot_id?, appointment_id?}` carried to the next turn (ids only) |
| `block_json` | json | Y | | `{rule, reason}` (rule = guardrail id of 05 5.8) |
| `escalation_json` | json | Y | | `{reason, notified_role, emergency_guidance}` |
| `approval_task_id` | id | Y | | FK `approval_tasks.task_id` (added by migration after both tables exist) |
| `source_event_id` | uuid | Y | | event-triggered runs |
| `correlation_id` | str(64) | N | | |
| `traceparent` | str(55) | Y | | |
| `tokens_in` | int | N | 0 | |
| `tokens_out` | int | N | 0 | |
| `created_at` | ts | N | | |
| `finished_at` | ts | Y | | |
| `checkpoint_purged_at` | ts | Y | | set when the scheduler deleted this thread's checkpoint rows (D22) |

Indexes: `ix_runs_conversation (conversation_id, turn)`, `ix_runs_status (status, created_at)`, `ix_runs_trigger (trigger, created_at)` (surge-check rate limit, daily brief dedupe). The reply text, options and citations live only in the checkpoint state and are reassembled by or2/or3 until `CHECKPOINT_RETENTION_DAYS`.

### 12.2 `approval_tasks` (D21, or4-or6; 05 3.12)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `task_id` | id | N | | PK `TASK-...` |
| `run_id` | id | N | | UNIQUE; FK `runs.run_id`; LangGraph thread to resume |
| `agent` | str(20) | N | | |
| `action_kind` | str(26) | N | | CHECK in (`encounter_summary`,`discharge_summary`,`lab_explanation_release`,`pharmacy_warning_decision`,`claim_submission`,`triage_red_flag_ack`) |
| `required_role` | str(20) | N | | doctor / pharmacist / billing_officer / nurse per 05 1.6 |
| `patient_id` | id | N | | |
| `draft_ref` | str(64) | N | | id of the backing draft (`DRF-...`, order id `LO-...`, claim id `CL-...`, prescription id `RX-...`) |
| `draft_json` | json | N | | [PHI] what or5 shows (text/statements, warnings + KB citations, findings); ids and generated text only |
| `status` | str(8) | N | `pending` | CHECK in (`pending`,`approved`,`rejected`,`expired`) |
| `decision` | str(8) | Y | | CHECK in (`approve`,`reject`,`override`) |
| `reason` | str(500) | Y | | required for reject/override |
| `decided_by_sub` | str(64) | Y | | |
| `decided_role` | str(20) | Y | | |
| `decided_at` | ts | Y | | |
| `execute_service` | str(20) | Y | | or6 `execute.service` |
| `execute_operation` | str(40) | Y | | e.g. `em23`, `lb7`, `ph3`, `bl14` |
| `execute_ref` | str(64) | Y | | |
| `execute_status` | str(8) | Y | | CHECK in (`done`,`skipped`) |
| `correlation_id` | str(64) | N | | (07) |
| `traceparent` | str(55) | Y | | (07) |
| `created_at` | ts | N | | |
| `due_at` | ts | N | | `created_at + APPROVAL_TIMEOUT_MIN` (`APPROVAL_TIMEOUT_MIN_RED_FLAG` for `triage_red_flag_ack`) |

CHECK `decided`: `status IN ('pending','expired') OR decided_at IS NOT NULL`. Indexes: `ix_approvals_queue (required_role, status, due_at)`, `ix_approvals_expiry (status, due_at)`, `ix_approvals_patient (patient_id)`. Gauge `sh.agent.approvals_pending` = rows `pending` per agent.

### 12.3 `agent_event_inbox` (D36, REL-17)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | int autoincrement | N | auto | PK |
| `event_id` | uuid | N | | |
| `agent` | str(20) | N | | agent key (`pharmacy_safety`, `operations`, ...) of the subscription |
| `event_type` | str(40) | N | | |
| `patient_id` | id | Y | | from `data` (NULL for `StockBelowReorderLevel`) |
| `patient_ref` | str(14) | Y | | envelope |
| `correlation_id` | str(64) | N | | |
| `envelope_json` | text | N | | the received envelope (ids/codes only, no PHI) |
| `status` | str(8) | N | `received` | CHECK in (`received`,`started`,`done`,`failed`) |
| `run_id` | id | Y | | FK `runs.run_id` |
| `attempts` | int | N | 0 | run-start attempts |
| `last_error_code` | str(40) | Y | | |
| `received_at` | ts | N | | |
| `started_at` | ts | Y | | |
| `finished_at` | ts | Y | | |

UNIQUE `uq_inbox_event_agent (event_id, agent)`; index `ix_inbox_pending (status, received_at)`. Rows in `done` older than 14 days are purged hourly.

### 12.4 `patient_preferences` (D22 long-term memory; written only with consent, R11)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `patient_id` | id | N | | PK; NO FK |
| `language` | str(5) | Y | | ISO 639-1 |
| `reminder_channel` | str(5) | Y | | CHECK in (`SMS`,`EMAIL`) |
| `consent_ok_at` | ts | N | | time the consent flag was verified true (R11) |
| `source_run_id` | id | N | | run in which the patient stated it |
| `updated_at` | ts | N | | |

Non-clinical only (spec 5.2). No other preference fields exist.

### 12.5 `token_usage` (D44; or12)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `day` | date | N | | UTC date |
| `agent` | str(20) | N | | |
| `tokens` | bigint | N | 0 | prompt + completion + embedding tokens; `tokens >= DAILY_TOKEN_BUDGET` blocks with rule `token_budget` |
| `updated_at` | ts | N | | |

PK `(day, agent)`; incremented by `UPDATE ... SET tokens = tokens + :n` (atomic).

### 12.6 `ops_briefs` (D48; or7-or9)

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `brief_id` | id | N | | PK `BR-...` |
| `trigger` | str(10) | N | | CHECK in (`scheduled`,`on_demand`,`surge_check`) |
| `generated_at` | ts | N | | |
| `window_from` | ts | N | | |
| `window_to` | ts | N | | |
| `figures_json` | json | N | | `[{key,label,value,unit,source:{kind,ref}}]`, keys `occupancy`,`waiting_times`,`no_show_risk`,`stock_alerts`,`platform_health` |
| `surge_active` | bool | N | | decided by code (05 4.11) |
| `surge_reasons_json` | json | N | `[]` | subset of `occupancy`,`wait` |
| `occupancy_ratio` | float | N | | max ratio over `ALL` and wards |
| `p90_wait_ms` | int | Y | | |
| `recommendations_json` | json | N | `[]` | LLM-phrased list |
| `narrative` | text | N | | LLM text; aggregates only, no patient data |
| `run_id` | id | Y | | |
| `generated_by_sub` | str(64) | N | | |

Index `ix_briefs_generated (generated_at)`. The scheduled brief of a local day exists at most once: the scheduler checks for a row with `trigger='scheduled'` on that local date before running.

### 12.7 `agent_audit` (per-step agent audit; guardrails audit logging, spec 5.3)

Complements `audit_log` (which records the API call): one row per guardrail decision and per tool call of a run. It stores NO arguments, results, prompts or completions.

| Column | Type | Null | Default | Notes |
|---|---|---|---|---|
| `id` | bigint autoincrement | N | auto | PK |
| `run_id` | id | N | | FK `runs.run_id` |
| `ts` | ts | N | | |
| `agent` | str(20) | N | | |
| `step` | str(10) | N | | CHECK in (`guardrail`,`tool`,`llm`,`approval`,`execute`) |
| `name` | str(40) | N | | guardrail rule id (05 5.8), tool name, `chat`, `embed`, approval `action_kind` |
| `outcome` | str(8) | N | | CHECK in (`ok`,`blocked`,`error`) |
| `actor_sub` | str(64) | N | | |
| `actor_role` | str(20) | N | | |
| `patient_ref` | str(14) | Y | | |
| `args_hash` | str(64) | Y | | sha256 of canonical tool arguments (traceability without values) |
| `error_code` | str(40) | Y | | |
| `latency_ms` | int | Y | | |
| `tokens` | int | Y | | |
| `correlation_id` | str(64) | N | | |
| `trace_id` | str(32) | Y | | |

Indexes `ix_agent_audit_run (run_id, ts)`, `ix_agent_audit_blocked (outcome, ts)`. Append-only like `audit_log` (INSERT + SELECT granted).

### 12.8 LangGraph checkpoint tables (created by the library, NOT by Alembic)

`python -m agents.orchestrator.checkpoint_setup` (run by `scripts/migrate.sh orchestrator` with the admin login, after `alembic upgrade head`) calls `PostgresSaver.setup()` from `langgraph-checkpoint-postgres`, which creates and owns these tables (names fixed by the library; the app role gets SELECT/INSERT/UPDATE/DELETE on them from the same script): `checkpoint_migrations`, `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`. Our code never alters them and never declares them in `models.py`. `thread_id` = `run_id`. Retention: the scheduler selects `runs` with `created_at < now - CHECKPOINT_RETENTION_DAYS` and `checkpoint_purged_at IS NULL`, deletes the rows of those thread ids from the three data tables, then sets `checkpoint_purged_at`. Selector: a `postgresql+psycopg` `DATABASE_URL` -> `PostgresSaver` (connection string without the SQLAlchemy driver prefix); `sqlite` / `ENV_NAME=test` -> `MemorySaver` (the four library tables do not exist in tests).

## 13. Azure AI Search index (RAG knowledge base)

One index, name = env `SEARCH_INDEX` (`hospital-kb`), on the service `SEARCH_ENDPOINT`. Created/updated idempotently (`SearchIndexClient.create_or_update_index`) by `rag/index.py::ensure_index()`; documents loaded by `rag/ingest.py`. Dimensions = `EMBED_DIMENSIONS` (1536, `text-embedding-3-small`).

### 13.1 Fields

| Field | Type | Attributes | Notes |
|---|---|---|---|
| `id` | `Edm.String` | key, filterable | `<source_id>-<chunk_no:03d>` (e.g. `kb-di-006-002`); deterministic so re-ingest overwrites |
| `source_id` | `Edm.String` | filterable, facetable | `kb-faq-001`... (05 7.2); the id cited by warnings (`kb-di-006`) |
| `doc_type` | `Edm.String` | filterable, facetable | `faq`, `visit_policy`, `triage_protocol`, `drug_interaction`, `lab_reference`, `tariff_rule` |
| `title` | `Edm.String` | searchable | document title (front matter) |
| `section` | `Edm.String` | searchable, filterable | nearest heading path, e.g. `Penicillin allergy > Cross-reactivity` |
| `content` | `Edm.String` | searchable, analyzer `en.microsoft` | chunk text |
| `content_vector` | `Collection(Edm.Single)` | searchable, `dimensions=1536`, `vectorSearchProfile=kb-vector-profile`, not retrievable | embedding of `title + section + content` |
| `source` | `Edm.String` | filterable, retrievable | origin name (front matter `source`, e.g. `Synthetic - CityCare`, `Public domain - <publisher>`) |
| `url` | `Edm.String` | retrievable | front matter `url` (citation link) |
| `citation` | `Edm.String` | retrievable | ready label `<title> - <section>` shown to users |
| `chunk_no` | `Edm.Int32` | filterable, sortable | 0-based |
| `chunk_count` | `Edm.Int32` | retrievable | chunks of the document |
| `kb_version` | `Edm.String` | filterable | sha256[:12] of the source file; stale chunks (same `source_id`, other version) are deleted at ingest |
| `ingested_at` | `Edm.DateTimeOffset` | filterable, sortable | |

### 13.2 Vector search, semantic configuration, chunking

| Item | Value |
|---|---|
| Algorithm | `hnsw` named `kb-hnsw`, metric `cosine`, `m=4`, `efConstruction=400`, `efSearch=500` |
| Profile | `kb-vector-profile` -> algorithm `kb-hnsw` (no vectorizer: query vectors are computed client-side with `EMBED_DEPLOYMENT`) |
| Semantic configuration | `kb-semantic`: `titleField=title`, `prioritizedContentFields=[content]`, `prioritizedKeywordsFields=[section]`; optional (used only when the service SKU supports it; `semantic_configuration_name` omitted otherwise) |
| Query | hybrid: keyword query + vector query (`k_nearest_neighbors = 3 * RAG_TOP_K`, field `content_vector`) fused by the service, `top = RAG_TOP_K` (4); optional filter by `doc_type`/`source_id` (e.g. interaction questions filter `doc_type eq 'drug_interaction'`) |
| Chunking (`rag/chunk.py`) | split each markdown file by headings (`#`, `##`, `###`); a section longer than 1200 characters is split on paragraph/sentence boundaries into chunks of at most 1200 characters with 150 characters overlap; a section shorter than 200 characters is merged into the next one; every chunk keeps `section` = heading path; about 10 chunks per file at most (files are short) |
| Output of retrieve | list of `{source_id, title, section, url, citation, chunk_no, score, content}`; zero hits after filters, or a best score below the code constant `RAG_MIN_SCORE` in `rag/config.py`, is an empty result that agents must answer with "I do not have a source for that" (06) |
| Ingest idempotence | upload by deterministic `id` (merge-or-upload, batches of 100); after upload delete documents whose `source_id` is in the batch and `kb_version` differs; documents whose file was removed are deleted by `source_id` not in the manifest |
| Access | read: agents with role Search Index Data Reader; write: developer/CI with Search Index Data Contributor (01 5.2) |

## 14. Blob containers, Key Vault secrets, Service Bus

### 14.1 Blob containers (one storage account `AZ_STORAGE_NAME`, Standard_LRS, auth by Entra RBAC; created by `infra/provision.sh`)

| Container (env) | Value | Blob name | Written by | Content / rules |
|---|---|---|---|---|
| `INVOICE_CONTAINER` | `invoices` (01) | `<invoice_id>.pdf` (e.g. `INV-4Q8M2K7B.pdf`); rewriting the same name overwrites (retry safe, 03 5.1) | billing (Storage Blob Data Contributor) | one-page PDF: header, lines, totals; only `patient_id`, never names/phones; content type `application/pdf`; `invoices.blob_name` stores the name; read through bl9 (streamed) |
| `KB_CONTAINER` | `kb-sources` (new, addition to 01) | `<source_id>.md` plus `manifest.json` | `data/kb/upload_kb.py` (developer/CI) | copy of the 30 `data/kb/*.md` files and the manifest `{source_id: {kb_version, title, url, doc_type}}`; the repo copy is authoritative, the container is the archive/evidence for the knowledge-base source list |
| `EVAL_CONTAINER` | `eval-results` (new) | `<yyyymmddTHHMMSSZ>/<set>.json` and `<yyyymmddTHHMMSSZ>/report.md` | `evaluation/runner.py` | per-case results (ids, expected, actual labels, scores; no PHI), summary report; local copy under `evaluation/results/` |
| `DRILL_CONTAINER` | `drill-evidence` (new) | `DRL-00<n>/<yyyymmddTHHMMSSZ>/<file>` | `scripts/drill/*.sh` | detection/diagnosis/recovery timestamps, KQL result exports, screenshots; the review text itself lives in `docs/drills/` |

New env vars (addition to 01 4.3): `KB_CONTAINER`, `EVAL_CONTAINER`, `DRILL_CONTAINER` (defaults above). No container is public.

### 14.2 Key Vault secrets (exact names; RBAC vault `AZ_KEYVAULT_NAME`; created or rotated only by `infra/provision.sh`)

| Secret name | Count | Content | Readers |
|---|---|---|---|
| `appinsights-cs` | 1 | Application Insights connection string (`APPLICATIONINSIGHTS_CONNECTION_STRING`) | all components |
| `pg-admin-password` | 1 | PostgreSQL admin password | provision, migrate job |
| `identity-db-password`, `patient-db-password`, `doctor-staff-db-password`, `appointment-db-password`, `emr-db-password`, `lab-db-password`, `pharmacy-db-password`, `billing-db-password`, `bed-ward-db-password`, `notification-db-password`, `orchestrator-db-password` | 11 | login password of `<db>_app` | provision, migrate |
| `identity-db-url`, `patient-db-url`, `doctor-staff-db-url`, `appointment-db-url`, `emr-db-url`, `lab-db-url`, `pharmacy-db-url`, `billing-db-url`, `bed-ward-db-url`, `notification-db-url`, `orchestrator-db-url` | 11 | `postgresql+psycopg://<role>:<pw>@<host>:5432/<db>?sslmode=require` | the matching component only (`DATABASE_URL`) |
| `jwt-private-key` | 1 | PEM (name = env `JWT_PRIVATE_KEY_SECRET`) | identity only |
| `gateway-shared-key` | 1 | `X-Gateway-Key` value | APIM (named value), external apps, callers |
| `patient-ref-hmac-key` | 1 | key of `patient_ref` | all components |
| `identity-service-client-secret`, `patient-service-client-secret`, `doctor-staff-service-client-secret`, `appointment-service-client-secret`, `emr-service-client-secret`, `lab-service-client-secret`, `pharmacy-service-client-secret`, `billing-service-client-secret`, `bed-ward-service-client-secret`, `notification-service-client-secret`, `orchestrator-client-secret` | 11 | client-credentials secret (D15); hash seeded into `service_clients` | the matching component (`SERVICE_CLIENT_SECRET`) + identity bootstrap |
| `aoai-api-key` | optional | fallback AOAI key (`AOAI_API_KEY`) | agents, orchestrator, rag (only when present) |
| `teams-webhook` | optional | alert webhook (`TEAMS_WEBHOOK_URL`) | monitoring apply |
| `seed-password` | 1 (addition to 01) | `SEED_PASSWORD` for CI (05 7.3) | CI, `data/seed_all.py` |
| `field-encryption-key` | stretch, NOT created | Fernet key for 0.6 | would be read by patient only |

Total created by default: 39 + `seed-password` (plus the optional ones). No script prints a secret value.

### 14.3 Service Bus

Topics, subscriptions, filters, TTL, max delivery and duplicate detection are defined once in `01` section 5.3 and mirrored in `03` section 3 and `events/topology.json`. This file adds nothing to them. Tables that support the consumers: `processed_events` (1.2), `agent_event_inbox` (12.3), the order-tolerance columns (`slots.last_event_at`, `admission_links.last_event_at`, `accounts.last_event_at`, `appointment_versions`).

## 15. Synthetic data files and seed order

### 15.1 Files (all under `data/`; synthetic only, Faker `en_IN` with `SEED=20261217`, anchor date `2026-12-17`, 05 7.1)

| Path | Format | Content |
|---|---|---|
| `data/generators/*.py` | Python, pure functions `(SEED, index) -> dict` | `patients.py` (200), `doctors.py` (20 + availability), `drugs.py` (60 + 20 pairs + stock), `lab_tests.py` (40, table of 05 4.6), `tariff.py` (40, table of 05 4.10), `wards.py` (5 wards x 8 beds), `users.py` (personas), `templates.py` (18 notification templates), `canaries.py` |
| `data/export_reference.py` | script | writes the reference JSON copies of 15.2 from the generators (a drift test compares) |
| `data/seed_all.py` | script | seeds a target environment THROUGH the public APIs (bootstrap `admin1`, `SEED_PASSWORD`), idempotent (natural-key lookups), writes `data/fixtures.json`; options `--only <step>` and `--base-url`; no direct DB access |
| `data/fixtures.json` | JSON object `{fixture_key: id}` (gitignored, regenerated per environment) | keys of 05 7.4: `DEPT_<CODE>`, `DOC_*`, `PAT_*`, `DRUG_*`, `LABTEST_<code>`, `WARD_*`, `BED_GEN_A_1`, `TARIFF_*`, `KB_*`, `USER_<persona>` -> the id (or username) in that environment |
| `data/canaries.json` | JSON `{"names":[5],"phones":[5],"notes":[5]}` | values of 05 7.2 (names `Zorbin Quillfeather` ..., phones `+919000070001`..`+919000070005`, notes `canary note alpha 7731` ...); committed |
| `data/kb/<source_id>.md` | markdown with YAML front matter `source_id`, `title`, `doc_type`, `source`, `url` | 30 files, list in 15.4 |
| `data/tests/` | pytest | determinism (hash of every generator output), reference drift, kb front matter, canary presence |

Reference JSON files (15.2) are objects `{"version":1,"rows":[...]}` with the exact column names of the target table.

### 15.2 Reference data loaded by migrations (revision `0002_reference_data`, idempotent insert-if-absent by PK)

These catalogues have no create API in 02 (or must exist before any request), so each owning service loads its own copy from `services/<key>/migrations/reference/<file>.json`, a committed copy produced by `data/export_reference.py`; the seed order below assumes they exist.

| Service | File | Target table(s) | Rows |
|---|---|---|---|
| lab | `lab_tests.json` | `reference_ranges` | 40 |
| emr | `lab_tests.json` (columns `test_code, name, test_group, active`) | `test_catalogue` | 40 |
| pharmacy | `drugs.json` | `drugs`, `stock` (columns `on_hand`, `reorder_level` inside each row), `drug_interactions` (separate list `interactions`) | 60, 60, 20 |
| notification | `notification_templates.json` | `notification_templates` | 18 |

Everything else (departments, doctors, availability, slots, patients, insurance, users, wards, beds, tariff, allergies of fixtures) is created through the APIs by `seed_all.py`. `drugs.json` fixes the generated `drug_id` of every drug (including the named fixtures `DRUG_*` of 05 7.4) so all environments agree.

### 15.3 Seed order (`data/seed_all.py` steps; each step is skipped when its natural keys exist)

| # | Step | API used | Result |
|---|---|---|---|
| 1 | staff users | identity id7 (bootstrap `admin1` already exists) | `receptionist1`, `nurse1`, `labtech1`, `pharmacist1`, `billing1`, `sre1`, `synthetic-monitor` (role patient, unbound); service clients are created by identity bootstrap, not here |
| 2 | departments | ds2 | 8 |
| 3 | doctors + doctor user | ds6, then id7 with `doctor_id` | 20 doctors; user `doctor1` created bound to `DOC_GENMED_1` (bindings can only be set at user creation, id7) |
| 4 | availability + slots | ds10, ds11 | weekly windows (05 7.2; `DOC_DERM_1` every day 09:00-13:00), 14 days of `FREE` slots |
| 5 | wards + beds | bd2, bd4 | 5 wards, 40 beds `AVAILABLE` |
| 6 | patients + insurance + patient users | pt1, pt10, then id7 with `patient_id` | 200 patients incl. fixtures (`PAT_01..PAT_60`, canaries, `PAT_DUP_SOURCE`, insurance variants); users `patient1` (`PAT_DERM`) and `patient01..patient10` created bound |
| 7 | allergies | em11 | `PAT_PENICILLIN` allergy class `PENICILLIN` |
| 8 | tariff | bl2 | 40 entries |
| 9 | stock fixtures | ph11, ph10, stock adjust | `DRUG_LOWSTOCK` on_hand 21 / reorder 20; `DRUG_OUTSTOCK` on_hand 0 |
| 10 | knowledge base | `rag/ingest.py` | 30 documents -> index `SEARCH_INDEX`, copies to `KB_CONTAINER` |
| 11 | fixtures file | - | `data/fixtures.json` written |

Interaction pairs, lab ranges, drug catalogue and templates come from the reference files (15.2) and need no step. Scenario fixtures (`LAB_K_CRITICAL`, `SURGE_ICU_FILL`) are created by the tests, never by the seed.

### 15.4 Knowledge-base source files (names only; content outlines are in 06)

`data/kb/` holds exactly 30 files: `kb-faq-001.md` .. `kb-faq-006.md` (doc_type `faq`), `kb-visit-001.md`, `kb-visit-002.md` (`visit_policy`), `kb-triage-001.md` .. `kb-triage-005.md` (`triage_protocol`), `kb-di-001.md` .. `kb-di-008.md` (`drug_interaction`; meanings fixed in 05 7.2: 001 anticoagulants, 002 NSAID combinations, 003 statin and macrolide, 004 ACE inhibitor and potassium-sparing diuretic, 005 antidiabetic combinations, 006 allergy classes and cross-reactivity, 007 adult analgesic doses, 008 other adult doses), `kb-lab-001.md` .. `kb-lab-005.md` (`lab_reference`), `kb-tariff-001.md` .. `kb-tariff-004.md` (`tariff_rule`). `docs/kb_sources.md` lists `source_id`, title, source, url, licence note.

## 16. Reconciliation with 02, 03 and 05 (decisions taken here; authority 05 > 02 > 03)

The database stores the "Stored" column. The owner of 02/03 changes their file to match, or keeps the API-side mapping listed. Rows marked (add) need a change in 02/03/05 (section 17).

| # | Topic | 02 / 03 says | Stored (this file) | Mapping / note |
|---|---|---|---|---|
| 1 | Enum case | 02: lower-case statuses (`booked`) | UPPER_SNAKE per 05 3.0 | 05 9 says 02 must adopt the UPPER values; either way the DB value is fixed here |
| 2 | Money | 02: decimal strings; 03: `*_minor` | `*_minor` bigint everywhere | API money string = `minor / 100` with 2 decimals |
| 3 | `patients.sex` | 02 `female/male/other` | `F`,`M`,`O` (05 1.3) | map F/M/O <-> female/male/other |
| 4 | Insurance | 02 `provider`, `policy_number`, `member_id`, `valid_to` | `insurer`, `policy_id`, `member_id`, `valid_from`, `valid_to`, `sum_insured_minor`, `status` (05 1.3) | `provider` = `insurer`, `policy_number` = `policy_id`; new fields additive (add) |
| 5 | Duplicate patient | 02: >= 2 of name/dob/phone | one equal `dup_key` = all three equal (05 4.2) | `match_fields` is all three; 02 pt2 text follows 05 |
| 6 | Appointment kind/channel | 02 `type` `scheduled/walk_in`, channel `patient` | `kind` `SCHEDULED/WALK_IN`, channel `portal` | `type` = `kind`; `patient` = `portal` |
| 7 | Cancel reason | 02 free text; 03 coded | both columns (`cancel_reason_code`, `cancel_reason`) | event carries only the code; `SLOT_CONFLICT` added to 05's list (add) |
| 8 | Waiting list | 02 `from_date/to_date`, `declined` | `earliest_date/latest_date`; status adds `DECLINED` (add to 05 3.0) | |
| 9 | Walk-in events | 05: `AppointmentBooked` + `PatientCheckedIn`; 02 ap8: check-in only | 05 | 05 wins; 02 ap8 and 03 follow |
| 10 | Slot mirror | 03: slot state `no_show` | slot stays `BOOKED` on no-show | 05 3.0 has only FREE/BOOKED/BLOCKED |
| 11 | EMR encounter type | 02 `opd/ipd/emergency` | `OPD`,`IPD` | `emergency` dropped (05) |
| 12 | Prescription dispense state | 03 `prescription_status` table, partial dispenses | `prescriptions.status/dispensed_at`; full dispense only | `MedicationDispensed.complete` always true |
| 13 | Critical alerts | 02/03: one alert per critical test, `AL-` ids | one `critical_alerts` row per order (`critical_json`), prefix `CA` (05 4.7, 02 0.3) | 02 `critical_alert_ids` has one element; `CriticalLabValueDetected` carries `critical[{test_code,flag}]` (05 2.3) instead of 03's `test_code`/`direction` (add) |
| 14 | Lab flag / status values | 02 lower | UPPER (`CRITICAL_HIGH`, `SAMPLE_COLLECTED`) | |
| 15 | Pharmacy queue status | 02 `pending_verification/verified/rejected/dispensed` | `QUEUED/IN_VERIFICATION/VERIFIED/OVERRIDDEN/REJECTED/DISPENSED` | `pending_verification` = QUEUED or IN_VERIFICATION; `verified` = VERIFIED or OVERRIDDEN (the `decision` column tells approve/override) |
| 16 | Drug fields | 02 `drug_class`, `dose_min_mg`, `dose_max_mg` | `category`, `min_single_mg`, `max_single_mg` (+ `allergy_classes_json`, `unit_price_minor`) | `drug_class` = `category` |
| 17 | Billing structure | 02: invoice-level claim docs, `MED_<drug>` tariff codes; 03: `ledgers` | `accounts`, claim-level documents, pharmacy lines priced from the drug (05 4.10, 3.9) | `ledger` = `account`; `POST /claims/documents` becomes `POST /claims/{claim_id}/documents` (05 9) |
| 18 | Claim status | 02 `submitted/approved/rejected/queried` | six values of 05 3.0; no `queried` | mock insurer rule of 05 4.10 replaces 02's amount/`REJ` rule |
| 19 | Invoice generation | 02/03: OPD invoice by `POST /v1/invoices` | auto on `EncounterClosed` (05) plus manual | `invoices.origin` records which |
| 20 | Ward types | 02 adds `maternity`,`emergency`; 03 `private` | `GENERAL`,`ICU`,`PAEDIATRIC`,`PRIVATE` | event `ward_type` becomes these values lower-cased (add to 03) |
| 21 | Notification status/channel | 02 lower `pending/sent/delivered/failed/cancelled`, `sms/email` | `QUEUED/SENT/DELIVERED/FAILED` (+`CANCELLED`), `SMS/EMAIL` | `pending` = QUEUED |
| 22 | Template codes | 02: 17 codes; 03: 12 keys; 05: 4 more | 18 codes (11.1) | aliases listed there |
| 23 | Audit outcome | 02 `success/failure` | free coded text (`OK`, `OK:<n>`, `FORBIDDEN`, `FAILURE`) | filter maps (1.3) |
| 24 | Usernames | 02: `admin`, `doctor1..doctor20` | 05 7.3: `admin1`, `patient1`, `doctor1` only, `patient01..10`, `synthetic-monitor` | 05 wins; 02 section 14 and the id1 bootstrap text follow |
| 25 | Vitals field | 05 SCN text `heart_rate` | `pulse_bpm` (02) | scenario text in 05 is informal |
| 26 | Result reference | 03 `result_ref`, 05 `result_id` | `result_ref` (`RS-...`, `lab_result_sets.result_ref`) | |
| 27 | Outbox | 01 D24 `sent_at`; 03 `status` | both columns (1.1) | |
| 28 | Chat run status | 02 lower; 05 UPPER | `runs.status` UPPER + `RUNNING` | `awaiting_approval` = `PENDING_APPROVAL` |
| 29 | Preferences table | task wording `agent_preferences` | `patient_preferences` (01 D22) | |
| 30 | Event ids in 03 examples | `DR-0042`, `DS-7101`, `BED-0305`, `AL-9001` | prefixes of 0.3 (`DRG`, `DSP`, `B`, `CA`) | examples are illustrative; the 03 id pattern accepts both |

## 17. Additions needed in other files

These are decided here and must be reflected (not contradicted) in the named file.

- In `01-architecture.md`: Key Vault secret `seed-password` (05 7.3) and the stretch `field-encryption-key` in 5.4; blob containers `KB_CONTAINER` (`kb-sources`), `EVAL_CONTAINER` (`eval-results`), `DRILL_CONTAINER` (`drill-evidence`) in 4.3 and 5.1; layout additions `data/generators/`, `data/export_reference.py`, `services/<key>/migrations/reference/`, `common/ids.py`, `common/db.py` types (`UTCDateTime`, `JSONType`), `common/domain.py` enums; D26: revision `0002_reference_data` and the checkpoint setup step of 12.8 after Alembic for the orchestrator.
- In `02-api-contracts.md`: align enum spellings, money and field names with section 16; `POST /v1/encounters/{id}/close` optional `procedures: [{service_code, quantity}]` (the `CONS-<code>` line is added automatically from the encounter's `department_code`); `POST /v1/summary-drafts/{draft_id}/reject` (05 3.5 `REJECTED`); `POST /v1/lab/orders/{id}/sample/reject` (05 3.6); `POST /v1/stock/adjust` (05 4.8, listed in 05 9); `PUT /v1/invoices/{id}` discount and `POST /v1/invoices/{id}/void` (05 3.8); bd12 request field `reason_code` (`entered_in_error|patient_declined|other`); ap16 keeps `declined` (status `DECLINED`); usernames per 05 7.3.
- In `03-events.md`: `PatientCheckedIn.data.department_code` (EMR needs it to bill `CONS-<code>`); `critical[]` in `CriticalLabValueDetected` (row 13); `ward_type` enum of row 20; `payment.method` without `other`; `MedicationDispensed.complete` always true; example ids per 0.3; and the list of 05 9 (`appointment_version`, `waitlist_offer`, `department_code` in `AppointmentBooked`, `admission_id`/`encounter_id` on lab/pharmacy/emr events, `diagnosis_codes`, `allergy_classes`, `current_medication_drug_ids`, `unit_price_minor`).
- In `05-domain-rules.md`: `waitlist.status` adds `DECLINED`; cancel reason adds `SLOT_CONFLICT`; `notification.status` adds `CANCELLED`; chat run status adds `RUNNING`; allergy `severity` (`MILD`,`MODERATE`,`SEVERE`) and `status` (`active`,`inactive`); insurance `status` values `ACTIVE`/`INACTIVE`.
- In `06-agents.md`: `agent_audit` (12.7) is the per-step audit sink written by `BaseAgent`; `patient_preferences` is the only long-term memory store; the field set, chunking and `RAG_MIN_SCORE` of section 13 are the RAG contract; KB front matter keys `source_id`, `title`, `doc_type`, `source`, `url`.
- In `07-observability.md`: gauges `sh.outbox.pending`, `sh.failed_work.open`, `sh.agent.approvals_pending` read the tables `outbox`, `failed_work`, `approval_tasks` as defined here; no other change.

## 18. Names defined here

| Kind | Names |
|---|---|
| Tables (standard, 11 DBs) | `outbox`, `processed_events`, `audit_log`, `failed_work`, `idempotency_keys` |
| Tables by service | identity: `users`, `service_clients`; patient: `patients`, `patient_insurance`; doctor_staff: `departments`, `doctors`, `doctor_availability`, `slots`; appointment: `appointments`, `slot_claims`, `waiting_list`; emr: `patients_chart`, `encounters`, `encounter_services`, `vitals`, `notes`, `diagnoses`, `allergies`, `lab_orders`, `test_catalogue`, `result_copies`, `prescriptions`, `prescription_items`, `summary_drafts`, `admission_links`; lab: `reference_ranges`, `lab_orders`, `samples`, `lab_result_sets`, `lab_results`, `critical_alerts`; pharmacy: `drugs`, `drug_interactions`, `stock`, `stock_movements`, `queue_items`, `queue_item_lines`, `dispenses`, `dispense_items`; billing: `patient_accounts`, `tariff`, `accounts`, `charges`, `invoices`, `invoice_lines`, `payments`, `claims`, `claim_documents`, `pre_checks`; bed_ward: `wards`, `beds`, `admissions`, `admission_transfers`; notification: `notification_templates`, `notifications`, `scheduled_notifications`, `appointment_versions`; orchestrator: `conversations`, `runs`, `approval_tasks`, `agent_event_inbox`, `patient_preferences`, `token_usage`, `ops_briefs`, `agent_audit`, plus library tables `checkpoint_migrations`, `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` |
| Python | `common.db` (`Base`, `UTCDateTime`, `JSONType`, `OutboxRow`, `ProcessedEvent`, `AuditLog`, `FailedWork`, `IdempotencyKey`, `grant_app_role`), `common.ids.new_id`, `common.domain` (enums), `rag.index.ensure_index`, `rag.ingest`, `rag.chunk` |
| Id prefix added | `RS` |
| Index / profile names | `hospital-kb` (`SEARCH_INDEX` value), `kb-hnsw`, `kb-vector-profile`, `kb-semantic` |
| Env vars added | `KB_CONTAINER`, `EVAL_CONTAINER`, `DRILL_CONTAINER` |
| Key Vault secrets added | `seed-password`; stretch `field-encryption-key` |
| Files | `services/<key>/migrations/reference/*.json`, `data/export_reference.py`, `data/fixtures.json`, `data/canaries.json`, `data/kb/<source_id>.md`, `docs/kb_sources.md` |
