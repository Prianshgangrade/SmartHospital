# `notification-service`

Templates, scheduled reminders, alerts, retries, and mock SMS/email delivery tracking.

## Ownership & Configuration

- **Component Key:** `notification` (`SERVICE_NAME=notification-service`)
- **Local / Compose Port:** `8110:8000`
- **Database:** Isolated PostgreSQL database `notification` (`DATABASE_URL_NOTIFICATION` or `DATABASE_URL`)
- **Alembic Config:** `services/notification/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/notification/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/audit`
- `GET /v1/notification-templates`
- `GET /v1/notification-templates/{template_code}`
- `PUT /v1/notification-templates/{template_code}`
- `GET /v1/notifications`
- `POST /v1/notifications`
- `GET /v1/notifications/schedule`
- `GET /v1/notifications/{notification_id}`
- `POST /v1/notifications/{notification_id}/retry`

## Domain Events

- **Published:** None
- **Consumed Subscriptions:**
- Topic `patient-events`: `PatientRegistered`
- Topic `appointment-events`: `AppointmentBooked`, `AppointmentRescheduled`, `AppointmentCancelled`
- Topic `lab-events`: `LabResultReady`, `CriticalLabValueDetected`, `CriticalLabValueOverdue`
- Topic `pharmacy-events`: `StockBelowReorderLevel`
- Topic `bed-ward-events`: `PatientAdmitted`, `PatientDischarged`
- Topic `billing-events`: `InvoiceGenerated`, `PaymentReceived`

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/notification/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/notification/tests/ -q

# Start service directly on port 8110
$env:SERVICE_NAME="notification-service"; .\.venv\Scripts\python.exe -m uvicorn services.notification.app.main:app --host 0.0.0.0 --port 8110
```
