#!/usr/bin/env bash
# Run Alembic migrations for all 10 services + orchestrator, checkpointer setup, and optional synthetic seed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

AZURE_JOB=0
SEED_DATA="${AUTO_SEED:-false}"
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --azure) AZURE_JOB=1 ;;
    --seed) SEED_DATA="true" ;;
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
  say "+ run alembic upgrade head for 10 services and orchestrator"
  say "+ python -m agents.orchestrator.checkpoint_setup"
  [ "$SEED_DATA" = "true" ] && say "+ python scripts/seed_all.py"
  exit 0
fi

INI_FILES=(
  "services/identity/alembic.ini"
  "services/patient/alembic.ini"
  "services/doctor_staff/alembic.ini"
  "services/appointment/alembic.ini"
  "services/emr/alembic.ini"
  "services/lab/alembic.ini"
  "services/pharmacy/alembic.ini"
  "services/billing/alembic.ini"
  "services/bed_ward/alembic.ini"
  "services/notification/alembic.ini"
  "agents/orchestrator/alembic.ini"
)

cd "$ROOT_DIR"
for ini in "${INI_FILES[@]}"; do
  echo "[migrate] alembic -c $ini upgrade head"
  "$PY" -m alembic -c "$ini" upgrade head
done

"$PY" -m agents.orchestrator.checkpoint_setup

if [ "$SEED_DATA" = "true" ]; then
  echo "[migrate] running synthetic seed scripts/seed_all.py"
  "$PY" scripts/seed_all.py
  echo "[migrate] ingesting local knowledge base rag.ingest"
  "$PY" -m rag.ingest --recreate
fi

echo "Migrations and checkpointer setup complete."
