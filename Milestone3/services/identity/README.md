# `identity-service`

Users, roles, RS256 JWKS/OIDC, token issuance, and access audit.

## Ownership & Configuration

- **Component Key:** `identity` (`SERVICE_NAME=identity-service`)
- **Local / Compose Port:** `8101:8000`
- **Database:** Isolated PostgreSQL database `identity` (`DATABASE_URL_IDENTITY` or `DATABASE_URL`)
- **Alembic Config:** `services/identity/alembic.ini` (`migrations/`)
- **OpenAPI Spec:** `services/identity/openapi.json`

## API Endpoints

- `GET /.well-known/jwks.json`
- `GET /.well-known/openid-configuration`
- `GET /health`
- `GET /metrics`
- `GET /ready`
- `GET /v1/admin/failed-work`
- `POST /v1/admin/failed-work/{id_}/discard`
- `POST /v1/admin/failed-work/{id_}/redrive`
- `GET /v1/audit`
- `POST /v1/auth/login`
- `GET /v1/auth/me`
- `POST /v1/auth/token`
- `GET /v1/roles`
- `GET /v1/users`
- `POST /v1/users`
- `PUT /v1/users/{sub}`

## Domain Events

- **Published:** None
- **Consumed Subscriptions:**
- None

## Run Locally & Test

```powershell
# Run Alembic migration
.\.venv\Scripts\python.exe -m alembic -c services/identity/alembic.ini upgrade head

# Run unit & contract tests
.\.venv\Scripts\python.exe -m pytest services/identity/tests/ -q

# Start service directly on port 8101
$env:SERVICE_NAME="identity-service"; .\.venv\Scripts\python.exe -m uvicorn services.identity.app.main:app --host 0.0.0.0 --port 8101
```
