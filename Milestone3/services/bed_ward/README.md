# `bed-ward-service`

Wards, beds, occupancy tracking, admission/transfer/discharge lifecycle.

## Ownership & Configuration

- **Component Key:** `bed_ward` (`SERVICE_NAME=bed-ward-service`)
- **Local / Compose Port:** `8109:8000`
- **Database:** Isolated PostgreSQL database `bed_ward` (`DATABASE_URL_BED_WARD` or `DATABASE_URL`)
- **Alembic Config:** `services/bed_ward/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/bed_ward/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/admissions`
- `POST /v1/admissions`
- `GET /v1/admissions/{admission_id}`
- `POST /v1/admissions/{admission_id}/cancel`
- `POST /v1/admissions/{admission_id}/discharge`
- `POST /v1/admissions/{admission_id}/transfer`
- `GET /v1/audit`
- `GET /v1/beds`
- `POST /v1/beds`
- `GET /v1/beds/occupancy`
- `PUT /v1/beds/{bed_id}`
- `GET /v1/wards`
- `POST /v1/wards`

## Domain Events

- **Published:** `AdmissionCancelled`, `PatientAdmitted`, `PatientDischarged`
- **Consumed Subscriptions:**
- None

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/bed_ward/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/bed_ward/tests/ -q

# Start service directly on port 8109
$env:SERVICE_NAME="bed-ward-service"; .\.venv\Scripts\python.exe -m uvicorn services.bed_ward.app.main:app --host 0.0.0.0 --port 8109
```
