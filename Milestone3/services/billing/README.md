# `billing-service`

Charge accumulation, OPD/IPD invoicing, PDF generation (local + Azure Blob), payments, and claims precheck.

## Ownership & Configuration

- **Component Key:** `billing` (`SERVICE_NAME=billing-service`)
- **Local / Compose Port:** `8108:8000`
- **Database:** Isolated PostgreSQL database `billing` (`DATABASE_URL_BILLING` or `DATABASE_URL`)
- **Alembic Config:** `services/billing/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/billing/openapi.json`

## API Endpoints

- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/audit`
- `GET /v1/charges`
- `POST /v1/charges`
- `POST /v1/charges/{charge_id}/void`
- `GET /v1/claims`
- `POST /v1/claims`
- `POST /v1/claims/documents`
- `POST /v1/claims/precheck`
- `GET /v1/claims/{claim_id}`
- `GET /v1/invoices`
- `POST /v1/invoices`
- `GET /v1/invoices/{invoice_id}`
- `GET /v1/invoices/{invoice_id}/payments`
- `GET /v1/invoices/{invoice_id}/pdf`
- `POST /v1/mock-insurer/claims`
- `POST /v1/payments`
- `GET /v1/tariff`
- `PUT /v1/tariff/{tariff_code}`

## Domain Events

- **Published:** `InvoiceGenerated`, `PaymentReceived`
- **Consumed Subscriptions:**
- Topic `patient-events`: `PatientRegistered`
- Topic `emr-events`: `EncounterClosed`
- Topic `lab-events`: `LabResultReady`
- Topic `pharmacy-events`: `MedicationDispensed`
- Topic `bed-ward-events`: `PatientAdmitted`, `PatientDischarged`, `AdmissionCancelled`

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/billing/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/billing/tests/ -q

# Start service directly on port 8108
$env:SERVICE_NAME="billing-service"; .\.venv\Scripts\python.exe -m uvicorn services.billing.app.main:app --host 0.0.0.0 --port 8108
```
