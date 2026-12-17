#!/usr/bin/env bash
# Instant rollback: shift 100% Container App ingress traffic back to the previous revision (01 section 6.2).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

KEYS=()
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    *) KEYS+=("$arg") ;;
  esac
done

load_env_file "$ENV_FILE"
load_env_file "$GEN_FILE"
export DRY

AZ_RESOURCE_GROUP="${AZ_RESOURCE_GROUP:-rg-smarthospital}"
AZ_APP_PREFIX="${AZ_APP_PREFIX:-}"

[ "${#KEYS[@]}" -gt 0 ] || KEYS=("orchestrator")

for key in "${KEYS[@]}"; do
  [ "$key" = "all" ] && key="orchestrator"
  base="$(printf '%s' "$key" | tr '_' '-')"
  case "$key" in
    identity|patient|doctor_staff|appointment|emr|lab|pharmacy|billing|bed_ward|notification) base="${base}-service" ;;
    concierge|triage|clinical_docs|lab_results|pharmacy_safety|billing_insurance|operations) base="${base}-agent" ;;
  esac
  app_name="${AZ_APP_PREFIX:+$AZ_APP_PREFIX-}$base"
  if [ -n "$DRY" ]; then
    say "+ list active revisions for $app_name and set traffic=100 on previous healthy revision"
    continue
  fi
  require_env AZ_RESOURCE_GROUP
  prev="$(az containerapp revision list -g "$AZ_RESOURCE_GROUP" -n "$app_name" --query "[1].name" -o tsv | tr -d '\r')"
  [ -n "$prev" ] || die "No previous revision found for $app_name"
  azx containerapp ingress traffic set -g "$AZ_RESOURCE_GROUP" -n "$app_name" --revision-weight "${prev}=100" -o none
  say "Rolled back $app_name to revision $prev"
done
