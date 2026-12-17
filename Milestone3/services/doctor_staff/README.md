# `doctor-staff-service`

Departments, doctors, schedules, and weekly availability slots.

## Ownership & Configuration

- **Component Key:** `doctor_staff` (`SERVICE_NAME=doctor-staff-service`)
- **Local / Compose Port:** `8103:8000`
- **Database:** Isolated PostgreSQL database `doctor_staff` (`DATABASE_URL_DOCTOR_STAFF` or `DATABASE_URL`)
- **Alembic Config:** `services/doctor_staff/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/doctor_staff/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/audit`
- `GET /v1/departments`
- `POST /v1/departments`
- `PUT /v1/departments/{department_id}`
- `GET /v1/doctors`
- `POST /v1/doctors`
- `GET /v1/doctors/{doctor_id}`
- `PUT /v1/doctors/{doctor_id}`
- `GET /v1/doctors/{doctor_id}/availability`
- `PUT /v1/doctors/{doctor_id}/availability`
- `GET /v1/doctors/{doctor_id}/contact`
- `GET /v1/doctors/{doctor_id}/slots`
- `GET /v1/slots`
- `POST /v1/slots`
- `POST /v1/slots/generate`
- `GET /v1/slots/{slot_id}`
- `POST /v1/slots/{slot_id}/block`
- `POST /v1/slots/{slot_id}/unblock`

## Domain Events

- **Published:** None
- **Consumed Subscriptions:**
- Topic `appointment-events`: `AppointmentBooked`, `AppointmentRescheduled`, `AppointmentCancelled`, `AppointmentNoShow`

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/doctor_staff/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/doctor_staff/tests/ -q

# Start service directly on port 8103
$env:SERVICE_NAME="doctor-staff-service"; .\.venv\Scripts\python.exe -m uvicorn services.doctor_staff.app.main:app --host 0.0.0.0 --port 8103
```
