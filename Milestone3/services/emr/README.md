# `emr-service`

Encounters, vitals, clinical notes, diagnoses, allergies, lab orders, and prescriptions.

## Ownership & Configuration

- **Component Key:** `emr` (`SERVICE_NAME=emr-service`)
- **Local / Compose Port:** `8105:8000`
- **Database:** Isolated PostgreSQL database `emr` (`DATABASE_URL_EMR` or `DATABASE_URL`)
- **Alembic Config:** `services/emr/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/emr/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/allergies`
- `PUT /v1/allergies/{allergy_id}`
- `GET /v1/audit`
- `GET /v1/encounters`
- `POST /v1/encounters`
- `GET /v1/encounters/{encounter_id}`
- `POST /v1/encounters/{encounter_id}/close`
- `POST /v1/encounters/{encounter_id}/diagnoses`
- `POST /v1/encounters/{encounter_id}/notes`
- `POST /v1/encounters/{encounter_id}/orders`
- `GET /v1/encounters/{encounter_id}/summary`
- `GET /v1/encounters/{encounter_id}/summary-drafts`
- `POST /v1/encounters/{encounter_id}/summary-drafts`
- `POST /v1/encounters/{encounter_id}/vitals`
- `POST /v1/notes/{note_id}/amend`
- `GET /v1/notes/{note_id}/history`
- `GET /v1/orders`
- `POST /v1/patients/{patient_id}/allergies`
- `GET /v1/prescriptions`
- `POST /v1/prescriptions`
- `GET /v1/prescriptions/{prescription_id}`
- `GET /v1/results`
- `POST /v1/summary-drafts/{draft_id}/approve`
- `GET /v1/vitals`

## Domain Events

- **Published:** `EncounterClosed`, `LabOrdered`, `PrescriptionIssued`
- **Consumed Subscriptions:**
- Topic `patient-events`: `PatientRegistered`
- Topic `appointment-events`: `PatientCheckedIn`
- Topic `lab-events`: `LabResultReady`
- Topic `pharmacy-events`: `MedicationDispensed`
- Topic `bed-ward-events`: `PatientAdmitted`, `PatientDischarged`, `AdmissionCancelled`

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/emr/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/emr/tests/ -q

# Start service directly on port 8105
$env:SERVICE_NAME="emr-service"; .\.venv\Scripts\python.exe -m uvicorn services.emr.app.main:app --host 0.0.0.0 --port 8105
```
