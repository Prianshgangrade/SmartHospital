#!/usr/bin/env bash
# Initialize tables across all 10 service DBs + orchestrator DB and run checkpointer setup (D26).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

AZURE_JOB=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --azure) AZURE_JOB=1 ;;
  esac
done

load_env_file "$ENV_FILE"
load_env_file "$GEN_FILE"
export DRY

if [ "$AZURE_JOB" -eq 1 ]; then
  require_env AZ_RESOURCE_GROUP
  azx containerapp job start -g "$AZ_RESOURCE_GROUP" -n "${AZ_APP_PREFIX:+$AZ_APP_PREFIX-}migrate" -o none
  say "Triggered migrate job in $AZ_RESOURCE_GROUP"
  exit 0
fi

PY="${PYTHON_BIN:-$ROOT_DIR/.venv/Scripts/python.exe}"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python)"

if [ -n "$DRY" ]; then
  say "+ create schema metadata for 10 services and orchestrator"
  say "+ python -m agents.orchestrator.checkpoint_setup"
  exit 0
fi

"$PY" - <<'PYEOF'
from common.db import create_all, make_engine
from agents.orchestrator import checkpoint_setup
import importlib

MODULES = [
    ("identity-service", "services.identity.app.models"),
    ("patient-service", "services.patient.app.models"),
    ("doctor-staff-service", "services.doctor_staff.app.models"),
    ("appointment-service", "services.appointment.app.models"),
    ("emr-service", "services.emr.app.models"),
    ("lab-service", "services.lab.app.models"),
    ("pharmacy-service", "services.pharmacy.app.models"),
    ("billing-service", "services.billing.app.models"),
    ("bed-ward-service", "services.bed_ward.app.models"),
    ("notification-service", "services.notification.app.models"),
    ("orchestrator", "agents.orchestrator.models"),
    ("orchestrator", "agents.orchestrator.memory"),
]
for svc, mod in MODULES:
    importlib.import_module(mod)
    eng = make_engine(svc)
    create_all(eng)
checkpoint_setup.setup()
print("Migrations and checkpointer setup complete.")
PYEOF
