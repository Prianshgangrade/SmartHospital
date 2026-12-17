# `patient-service`

Patient registration, demographics, consent management, and duplicate checks.

## Ownership & Configuration

- **Component Key:** `patient` (`SERVICE_NAME=patient-service`)
- **Local / Compose Port:** `8102:8000`
- **Database:** Isolated PostgreSQL database `patient` (`DATABASE_URL_PATIENT` or `DATABASE_URL`)
- **Alembic Config:** `services/patient/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/patient/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/audit`
- `GET /v1/patients`
- `POST /v1/patients`
- `POST /v1/patients/duplicate-check`
- `GET /v1/patients/{patient_id}`
- `PUT /v1/patients/{patient_id}`
- `GET /v1/patients/{patient_id}/consent`
- `PUT /v1/patients/{patient_id}/consent`
- `GET /v1/patients/{patient_id}/contact`
- `GET /v1/patients/{patient_id}/insurance`
- `PUT /v1/patients/{patient_id}/insurance`

## Domain Events

- **Published:** `PatientRegistered`
- **Consumed Subscriptions:**
- None

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/patient/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/patient/tests/ -q

# Start service directly on port 8102
$env:SERVICE_NAME="patient-service"; .\.venv\Scripts\python.exe -m uvicorn services.patient.app.main:app --host 0.0.0.0 --port 8102
```
