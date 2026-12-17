#!/usr/bin/env bash
# Build/deploy/promote Container Apps revisions with canary traffic control (01 sections 6.1-6.5).
# Usage: scripts/deploy.sh [build|deploy|promote|all] [component ...] [--tag <sha7>] [--canary] [--dry-run]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

MODE="all"
TAG="${DEPLOY_TAG:-$(git -C "$ROOT_DIR" rev-parse --short=7 HEAD 2>/dev/null || echo dev0001)}"
CANARY_ONLY=0
KEYS=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    build|deploy|promote|all) MODE="$1" ;;
    --tag) shift; TAG="${1:-$TAG}" ;;
    --canary) CANARY_ONLY=1 ;;
    --dry-run) DRY=1 ;;
    *) KEYS+=("$1") ;;
  esac
  shift
done

load_env_file "$ENV_FILE"
load_env_file "$GEN_FILE"
export DRY

AZ_RESOURCE_GROUP="${AZ_RESOURCE_GROUP:-rg-smarthospital}"
AZ_ACR_NAME="${AZ_ACR_NAME:-acrsmarthospital}"
AZ_APP_PREFIX="${AZ_APP_PREFIX:-}"

ALL_COMPONENTS=(
  "identity:services/identity/Dockerfile:identity-service"
  "patient:services/patient/Dockerfile:patient-service"
  "doctor_staff:services/doctor_staff/Dockerfile:doctor-staff-service"
  "appointment:services/appointment/Dockerfile:appointment-service"
  "emr:services/emr/Dockerfile:emr-service"
  "lab:services/lab/Dockerfile:lab-service"
  "pharmacy:services/pharmacy/Dockerfile:pharmacy-service"
  "billing:services/billing/Dockerfile:billing-service"
  "bed_ward:services/bed_ward/Dockerfile:bed-ward-service"
  "notification:services/notification/Dockerfile:notification-service"
  "appointment_mcp:mcp_servers/appointment_mcp/Dockerfile:appointment-mcp"
  "patient_lite_mcp:mcp_servers/patient_lite_mcp/Dockerfile:patient-lite-mcp"
  "emr_read_mcp:mcp_servers/emr_read_mcp/Dockerfile:emr-read-mcp"
  "lab_mcp:mcp_servers/lab_mcp/Dockerfile:lab-mcp"
  "pharmacy_mcp:mcp_servers/pharmacy_mcp/Dockerfile:pharmacy-mcp"
  "billing_mcp:mcp_servers/billing_mcp/Dockerfile:billing-mcp"
  "operations_metrics_mcp:mcp_servers/operations_metrics_mcp/Dockerfile:operations-metrics-mcp"
  "concierge:agents/concierge/Dockerfile:concierge-agent"
  "triage:agents/triage/Dockerfile:triage-agent"
  "clinical_docs:agents/clinical_docs/Dockerfile:clinical-docs-agent"
  "lab_results:agents/lab_results/Dockerfile:lab-results-agent"
  "pharmacy_safety:agents/pharmacy_safety/Dockerfile:pharmacy-safety-agent"
  "billing_insurance:agents/billing_insurance/Dockerfile:billing-insurance-agent"
  "operations:agents/operations/Dockerfile:operations-agent"
  "orchestrator:agents/orchestrator/Dockerfile:orchestrator"
)

want_key() {
  local k="$1"
  if [ "${#KEYS[@]}" -eq 0 ] || [[ " ${KEYS[*]} " == *" all "* ]]; then
    return 0
  fi
  [[ " ${KEYS[*]} " == *" $k "* ]]
}

[ -n "$DRY" ] || require_env AZ_RESOURCE_GROUP AZ_ACR_NAME

for entry in "${ALL_COMPONENTS[@]}"; do
  IFS=':' read -r key df base_name <<< "$entry"
  want_key "$key" || continue
  app_name="${AZ_APP_PREFIX:+$AZ_APP_PREFIX-}$base_name"
  rev="${base_name}--g${TAG}"
  image="${AZ_ACR_NAME}.azurecr.io/${base_name}:${TAG}"

  if [ "$MODE" = "build" ] || [ "$MODE" = "all" ]; then
    azx acr build -r "$AZ_ACR_NAME" -t "${base_name}:${TAG}" -f "$df" "$ROOT_DIR" -o none
  fi
  if [ "$MODE" = "deploy" ] || [ "$MODE" = "all" ]; then
    azx containerapp update -g "$AZ_RESOURCE_GROUP" -n "$app_name" --image "$image" --revision-suffix "g${TAG}" -o none
    if [ "$CANARY_ONLY" -eq 1 ]; then
      azx containerapp revision label set -g "$AZ_RESOURCE_GROUP" -n "$app_name" --label canary --revision "$rev" -o none || true
    fi
  fi
  if [ "$MODE" = "promote" ] || { [ "$MODE" = "all" ] && [ "$CANARY_ONLY" -eq 0 ]; }; then
    azx containerapp ingress traffic set -g "$AZ_RESOURCE_GROUP" -n "$app_name" --revision-weight "${rev}=100" -o none
  fi
done

if [ "$MODE" = "all" ]; then
  if [ -n "$DRY" ]; then
    bash "$SCRIPT_DIR/apply_monitoring.sh" --dry-run
    bash "$ROOT_DIR/infra/apim/deploy_apim.sh" --dry-run
  else
    bash "$SCRIPT_DIR/apply_monitoring.sh"
    bash "$ROOT_DIR/infra/apim/deploy_apim.sh"
  fi
fi
