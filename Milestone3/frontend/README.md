# Web portal (frontend)

Simple web UI plus a same-origin reverse proxy, so the browser and test tools need only one port.

| | |
|---|---|
| Port | `8080` (`/`, `/health`, `/ready`, `/metrics`, `/api/services`) |
| Proxy | `/api/<service>/<path>` forwards to the service named in the URL: identity, patient, doctor-staff, appointment, emr, lab, pharmacy, billing, bed-ward, notification, orchestrator |
| Back-end URLs | env vars `IDENTITY_URL`, `PATIENT_URL`, ... `ORCHESTRATOR_URL` (defaults `http://localhost:81xx`) |

Forwards only the `authorization`, `content-type`, `idempotency-key`, `x-correlation-id` and `x-purpose` headers; adds `X-Gateway-Key` when `GATEWAY_SHARED_KEY` is set. Records HTTP metrics as service `frontend`.

## Run and test
```bash
python -m uvicorn frontend.app:app --port 8080
python -m pytest frontend -q
```
