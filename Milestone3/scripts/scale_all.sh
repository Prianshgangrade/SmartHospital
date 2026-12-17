#!/usr/bin/env bash
# Cost control idle scaling: scripts/scale_all.sh 0|1 [--dry-run] (01 section 6.5).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

TARGET=""
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    0|1) TARGET="$arg" ;;
  esac
done

[ -n "$TARGET" ] || die "Usage: scripts/scale_all.sh 0|1 [--dry-run]"

load_env_file "$ENV_FILE"
load_env_file "$GEN_FILE"
export DRY

AZ_RESOURCE_GROUP="${AZ_RESOURCE_GROUP:-rg-smarthospital}"
AZ_APP_PREFIX="${AZ_APP_PREFIX:-}"

ALWAYS_WARM=(
  identity-service patient-service doctor-staff-service appointment-service
  emr-service lab-service pharmacy-service billing-service bed-ward-service
  notification-service orchestrator concierge-agent
)
SCALE_TO_ZERO=(
  appointment-mcp patient-lite-mcp emr-read-mcp lab-mcp pharmacy-mcp billing-mcp operations-metrics-mcp
  triage-agent clinical-docs-agent lab-results-agent pharmacy-safety-agent billing-insurance-agent operations-agent
)

[ -n "$DRY" ] || require_env AZ_RESOURCE_GROUP

for base in "${ALWAYS_WARM[@]}"; do
  app_name="${AZ_APP_PREFIX:+$AZ_APP_PREFIX-}$base"
  min_rep="$TARGET"
  azx containerapp update -g "$AZ_RESOURCE_GROUP" -n "$app_name" --min-replicas "$min_rep" -o none
done

for base in "${SCALE_TO_ZERO[@]}"; do
  app_name="${AZ_APP_PREFIX:+$AZ_APP_PREFIX-}$base"
  azx containerapp update -g "$AZ_RESOURCE_GROUP" -n "$app_name" --min-replicas 0 -o none
done
