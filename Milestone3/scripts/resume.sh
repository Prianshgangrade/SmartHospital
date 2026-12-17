#!/usr/bin/env bash
# Resume paused PostgreSQL server and restore Container App minimum replicas (01 section 6.5).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

EXTRA=()
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1; EXTRA+=("--dry-run") ;;
  esac
done

load_env_file "$ENV_FILE"
load_env_file "$GEN_FILE"
export DRY

AZ_RESOURCE_GROUP="${AZ_RESOURCE_GROUP:-rg-smarthospital}"
AZ_PG_NAME="${AZ_PG_NAME:-pg-smarthospital}"

if [ -n "$DRY" ]; then
  say "+ az postgres flexible-server start -g $AZ_RESOURCE_GROUP -n $AZ_PG_NAME"
else
  require_env AZ_RESOURCE_GROUP AZ_PG_NAME
  azx postgres flexible-server start -g "$AZ_RESOURCE_GROUP" -n "$AZ_PG_NAME" -o none
fi

bash "$SCRIPT_DIR/scale_all.sh" 1 "${EXTRA[@]}"
