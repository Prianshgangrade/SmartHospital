# `lab-service`

Lab order tracking, specimen/result states, reference ranges, and critical value alerts.

## Ownership & Configuration

- **Component Key:** `lab` (`SERVICE_NAME=lab-service`)
- **Local / Compose Port:** `8106:8000`
- **Database:** Isolated PostgreSQL database `lab` (`DATABASE_URL_LAB` or `DATABASE_URL`)
- **Alembic Config:** `services/lab/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/lab/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/audit`
- `GET /v1/lab/critical-alerts`
- `POST /v1/lab/critical-alerts/{alert_id}/ack`
- `GET /v1/lab/orders`
- `GET /v1/lab/orders/{order_id}`
- `POST /v1/lab/orders/{order_id}/explanation-draft`
- `POST /v1/lab/orders/{order_id}/release`
- `GET /v1/lab/orders/{order_id}/results`
- `POST /v1/lab/orders/{order_id}/results`
- `POST /v1/lab/orders/{order_id}/sample`
- `GET /v1/lab/reference-ranges`
- `GET /v1/lab/reference-ranges/{test_code}`
- `PUT /v1/lab/reference-ranges/{test_code}`

## Domain Events

- **Published:** `CriticalLabValueDetected`, `CriticalLabValueOverdue`, `LabResultReady`
- **Consumed Subscriptions:**
- Topic `emr-events`: `LabOrdered`

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/lab/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/lab/tests/ -q

# Start service directly on port 8106
$env:SERVICE_NAME="lab-service"; .\.venv\Scripts\python.exe -m uvicorn services.lab.app.main:app --host 0.0.0.0 --port 8106
```
