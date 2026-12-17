# `pharmacy-service`

Prescription verification queue, drug inventory stock, dispensing, and low-stock alerts.

## Ownership & Configuration

- **Component Key:** `pharmacy` (`SERVICE_NAME=pharmacy-service`)
- **Local / Compose Port:** `8107:8000`
- **Database:** Isolated PostgreSQL database `pharmacy` (`DATABASE_URL_PHARMACY` or `DATABASE_URL`)
- **Alembic Config:** `services/pharmacy/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/pharmacy/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/audit`
- `POST /v1/dispense`
- `GET /v1/dispense/{dispense_id}`
- `GET /v1/drugs`
- `GET /v1/drugs/{drug_id}`
- `GET /v1/pharmacy/prescriptions/{prescription_id}`
- `GET /v1/pharmacy/queue`
- `POST /v1/pharmacy/queue/{prescription_id}/verify`
- `GET /v1/stock`
- `GET /v1/stock/{drug_id}`
- `POST /v1/stock/{drug_id}/receive`
- `PUT /v1/stock/{drug_id}/reorder-level`

## Domain Events

- **Published:** `MedicationDispensed`, `StockBelowReorderLevel`
- **Consumed Subscriptions:**
- Topic `emr-events`: `PrescriptionIssued`

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/pharmacy/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/pharmacy/tests/ -q

# Start service directly on port 8107
$env:SERVICE_NAME="pharmacy-service"; .\.venv\Scripts\python.exe -m uvicorn services.pharmacy.app.main:app --host 0.0.0.0 --port 8107
```
