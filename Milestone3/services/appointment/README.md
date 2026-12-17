# `appointment-service`

Slot search, race-safe booking, rescheduling, cancellation, check-in, and waiting list.

## Ownership & Configuration

- **Component Key:** `appointment` (`SERVICE_NAME=appointment-service`)
- **Local / Compose Port:** `8104:8000`
- **Database:** Isolated PostgreSQL database `appointment` (`DATABASE_URL_APPOINTMENT` or `DATABASE_URL`)
- **Alembic Config:** `services/appointment/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/appointment/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/appointments`
- `POST /v1/appointments`
- `GET /v1/appointments/slots`
- `GET /v1/appointments/waiting-times`
- `POST /v1/appointments/walk-in`
- `GET /v1/appointments/{appointment_id}`
- `PUT /v1/appointments/{appointment_id}`
- `POST /v1/appointments/{appointment_id}/cancel`
- `POST /v1/appointments/{appointment_id}/checkin`
- `POST /v1/appointments/{appointment_id}/complete`
- `POST /v1/appointments/{appointment_id}/start`
- `GET /v1/audit`
- `GET /v1/waiting-list`
- `POST /v1/waiting-list`
- `DELETE /v1/waiting-list/{waiting_id}`
- `POST /v1/waiting-list/{waiting_id}/accept`
- `POST /v1/waiting-list/{waiting_id}/decline`

## Domain Events

- **Published:** `AppointmentBooked`, `AppointmentCancelled`, `AppointmentNoShow`, `AppointmentRescheduled`, `PatientCheckedIn`
- **Consumed Subscriptions:**
- None

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/appointment/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/appointment/tests/ -q

# Start service directly on port 8104
$env:SERVICE_NAME="appointment-service"; .\.venv\Scripts\python.exe -m uvicorn services.appointment.app.main:app --host 0.0.0.0 --port 8104
```
