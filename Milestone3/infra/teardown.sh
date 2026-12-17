#!/usr/bin/env bash
# infra/teardown.sh - delete ONLY what infra/provision.sh created (resources tagged project=smarthospital) from the shared group.
#
#   bash infra/teardown.sh                       DRY LISTING: shows what would be deleted, deletes nothing (reads from Azure)
#   bash infra/teardown.sh --yes                 delete; asks you to TYPE the prefix (AZ_PREFIX) first
#   bash infra/teardown.sh --pause               stop the PostgreSQL server (cost saving), delete nothing
#
#   --suffix XYZ       act on the deployment with that suffix (default: AZ_SUFFIX from .env)
#   --all-suffixes     every deployment of this owner (needs AZ_OWNER_TAG), not just one suffix
#   --purge-kv         after deleting, purge the soft-deleted Key Vault(s) so the name can be reused
#   --purge-apim       after deleting, purge the soft-deleted API Management service(s)
#   --keep-budget      do not delete the budget
#
# Safety rules (all enforced below):
#   - it NEVER deletes the resource group, never touches anything without our tags, never runs subscription-scope deletes
#   - a resource is selected only when tags project=smarthospital AND deployment=<suffix> (AND owner=$AZ_OWNER_TAG when set)
#   - the reused Azure OpenAI account is never deleted by this script; the reused storage account only if it carries our tags
#   - refuses to run when AZ_RESOURCE_GROUP is empty
#   - role assignments given to OUR identities on the reused (untagged) resources are removed so no orphans remain
set -euo pipefail
# shellcheck source=infra/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

YES=""; PAUSE=""; ALL=""; PURGE_KV=""; PURGE_APIM=""; KEEP_BUDGET=""; NEW_SUFFIX=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES=1 ;; --pause) PAUSE=1 ;; --all-suffixes) ALL=1 ;; --purge-kv) PURGE_KV=1 ;; --purge-apim) PURGE_APIM=1 ;; --keep-budget) KEEP_BUDGET=1 ;;
    --suffix) NEW_SUFFIX="${2:?--suffix needs a value}"; shift ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac; shift
done

secure_tmpdir
load_env_file "$ENV_FILE"
[ -n "${AZ_RESOURCE_GROUP:-}" ] || { echo "ERROR: AZ_RESOURCE_GROUP is empty: refusing to run." >&2; exit 2; }
require_env AZ_PREFIX
[ -n "$NEW_SUFFIX" ] && AZ_SUFFIX="$NEW_SUFFIX"
if [ -n "$ALL" ]; then
  require_env AZ_OWNER_TAG; AZ_SUFFIX="${AZ_SUFFIX:-all}"
else
  [ -n "${AZ_SUFFIX:-}" ] || { echo "ERROR: AZ_SUFFIX is empty and --all-suffixes not given: refusing (the tag filter would be too wide)." >&2; exit 2; }
fi
export AZ_SUFFIX
AZ_OWNER_TAG="${AZ_OWNER_TAG:-}"
for v in "$AZ_SUFFIX" "$AZ_OWNER_TAG" "$AZ_RESOURCE_GROUP"; do
  [[ "$v" =~ ^[A-Za-z0-9._@\ -]*$ ]] || { echo "ERROR: unexpected characters in AZ_SUFFIX / AZ_OWNER_TAG / AZ_RESOURCE_GROUP" >&2; exit 2; }
done
derive_names
RG="$AZ_RESOURCE_GROUP"
az_login_check

# ---------------------------------------------------------------- selection
FILTER="tags.project=='${PROJECT_TAG_VALUE}'"
[ -n "$ALL" ] || FILTER="$FILTER && tags.deployment=='${AZ_SUFFIX}'"
[ -n "$AZ_OWNER_TAG" ] && FILTER="$FILTER && tags.owner=='${AZ_OWNER_TAG}'"

rank_of() { # dependency-safe order: children and consumers first
  case "$(printf '%s' "$1" | tr 'A-Z' 'a-z')" in
    microsoft.app/containerapps|microsoft.app/jobs) echo 1 ;;
    microsoft.insights/metricalerts|microsoft.insights/scheduledqueryrules|microsoft.insights/activitylogalerts|microsoft.insights/webtests|microsoft.insights/workbooks|microsoft.alertsmanagement/*|microsoft.portal/dashboards) echo 2 ;;
    microsoft.insights/actiongroups) echo 3 ;;
    microsoft.app/managedenvironments) echo 4 ;;
    microsoft.apimanagement/service) echo 5 ;;
    microsoft.servicebus/*|microsoft.search/*|microsoft.dbforpostgresql/*|microsoft.containerregistry/*) echo 6 ;;
    microsoft.insights/components) echo 7 ;;
    microsoft.operationalinsights/workspaces) echo 8 ;;
    microsoft.keyvault/vaults|microsoft.storage/*) echo 9 ;;
    microsoft.managedidentity/*) echo 10 ;;
    *) echo 9 ;;
  esac
}

LIST="$TMPD/list"; SORTED="$TMPD/sorted"; : > "$LIST"
az resource list -g "$RG" --query "[?${FILTER}].[id,type,name,location]" -o tsv --only-show-errors | tr -d '\r' > "$LIST"

while IFS=$'\t' read -r id type name loc; do
  [ -n "$id" ] || continue
  case "$(printf '%s' "$type" | tr 'A-Z' 'a-z')" in
    microsoft.cognitiveservices/accounts)
      if [ "$name" = "$AZ_AOAI_NAME" ]; then printf 'EXCLUDED (reused Azure OpenAI account is never deleted here): %s\n' "$name" >&2; continue; fi ;;
  esac
  printf '%s\t%s\t%s\t%s\t%s\n' "$(rank_of "$type")" "$id" "$type" "$name" "$loc"
done < "$LIST" | sort -t$'\t' -k1,1n -k4,4 > "$SORTED"

say "# teardown: group=$RG (never deleted) filter: project=$PROJECT_TAG_VALUE deployment=${ALL:+ALL}${ALL:-$AZ_SUFFIX} owner=${AZ_OWNER_TAG:-<any>}"

if [ -n "$PAUSE" ]; then
  n=0
  while IFS=$'\t' read -r _ id type name loc; do
    case "$(printf '%s' "$type" | tr 'A-Z' 'a-z')" in
      microsoft.dbforpostgresql/flexibleservers) n=$((n + 1)); say "stopping PostgreSQL server $name"; az postgres flexible-server stop -g "$RG" -n "$name" --only-show-errors -o none ;;
    esac
  done < "$SORTED"
  say "paused $n server(s). Restart with: az postgres flexible-server start -g $RG -n <name>"
  exit 0
fi

COUNT="$(wc -l < "$SORTED" | tr -d ' ')"
say "resources that carry our tags: $COUNT"
if [ "$COUNT" -gt 0 ]; then awk -F'\t' '{printf "  [%s] %-52s %s\n", $1, $4, $3}' "$SORTED"; fi
BUDGET_URL=""
if [ -z "$KEEP_BUDGET" ] && [ -z "$ALL" ]; then
  BUDGET_URL="https://management.azure.com/subscriptions/$(sub_id)/resourceGroups/${RG}/providers/Microsoft.Consumption/budgets/${AZ_BUDGET_NAME}?api-version=2023-05-01"
  if azexists rest --method get --url "$BUDGET_URL"; then say "  [budget] $AZ_BUDGET_NAME"; else BUDGET_URL=""; fi
fi
say "  never touched: resource group $RG, the reused Azure OpenAI account ($AZ_AOAI_NAME), anything without our tags"

if [ -z "$YES" ]; then
  say ""; say "DRY LISTING ONLY: nothing was deleted. To delete exactly the list above run again with --yes (you will be asked to type the prefix '$AZ_PREFIX')."
  exit 0
fi
[ "$COUNT" -gt 0 ] || [ -n "$BUDGET_URL" ] || { say "nothing to delete."; exit 0; }

printf 'Type the prefix (%s) to confirm deletion of the %s resource(s) above: ' "$AZ_PREFIX" "$COUNT"
read -r ANSWER || ANSWER=""
[ "$ANSWER" = "$AZ_PREFIX" ] || { echo "confirmation did not match: aborted, nothing deleted." >&2; exit 1; }

FAILED=0
# 1) role assignments of OUR identities on the reused, untagged resources (AOAI, storage): remove them, leave everyone else's
PIDS="$TMPD/pids"
az identity list -g "$RG" --query "[?${FILTER}].principalId" -o tsv --only-show-errors | tr -d '\r' > "$PIDS" || true
if [ -s "$PIDS" ]; then
  SUB="$(sub_id)"
  AOAI_SCOPE="/subscriptions/$SUB/resourceGroups/$AZ_AOAI_RG/providers/Microsoft.CognitiveServices/accounts/$AZ_AOAI_NAME"
  STG_SCOPE="/subscriptions/$SUB/resourceGroups/${AZ_STORAGE_RG:-$RG}/providers/Microsoft.Storage/storageAccounts/$AZ_STORAGE_NAME"
  for scope in "$AOAI_SCOPE" "$STG_SCOPE" "$STG_SCOPE/blobServices/default/containers/${INVOICE_CONTAINER:-invoices}"; do
    az role assignment list --scope "$scope" --query "[].[id,principalId]" -o tsv --only-show-errors 2>/dev/null | tr -d '\r' | while IFS=$'\t' read -r raid rpid; do
      if grep -Fxq "$rpid" "$PIDS"; then say "removing role assignment of our identity on ${scope##*/}"; az role assignment delete --ids "$raid" --only-show-errors || true; fi
    done
  done
fi
# 2) the resources, dependency-safe order
DELETED_KV=""; DELETED_APIM=""
while IFS=$'\t' read -r _ id type name loc; do
  [ -n "$id" ] || continue
  say "deleting [$type] $name"
  if az resource delete --ids "$id" --only-show-errors; then
    case "$(printf '%s' "$type" | tr 'A-Z' 'a-z')" in
      microsoft.keyvault/vaults) DELETED_KV="$DELETED_KV $name|$loc" ;;
      microsoft.apimanagement/service) DELETED_APIM="$DELETED_APIM $name|$loc" ;;
    esac
  else FAILED=$((FAILED + 1)); warn "failed to delete $name (dependency or lock?); re-run to retry"; fi
done < "$SORTED"
# 3) budget (not a taggable resource: deleted by its derived name)
if [ -n "$BUDGET_URL" ]; then say "deleting budget $AZ_BUDGET_NAME"; az rest --method delete --url "$BUDGET_URL" --only-show-errors -o none || FAILED=$((FAILED + 1)); fi
# 4) optional purges of soft-deleted names
if [ -n "$PURGE_KV" ]; then
  for e in $DELETED_KV; do say "purging Key Vault ${e%%|*}"; az keyvault purge --name "${e%%|*}" --location "${e##*|}" --only-show-errors -o none || FAILED=$((FAILED + 1)); done
fi
if [ -n "$PURGE_APIM" ]; then
  for e in $DELETED_APIM; do say "purging API Management ${e%%|*}"; az apim deletedservice purge --service-name "${e%%|*}" --location "${e##*|}" --only-show-errors -o none || FAILED=$((FAILED + 1)); done
fi
[ -n "$DELETED_KV" ] && [ -z "$PURGE_KV" ] && say "note: Key Vault is soft-deleted (7 day retention); use --purge-kv to free the name now."
[ "$FAILED" -eq 0 ] && say "RESULT: teardown complete." || { say "RESULT: $FAILED step(s) failed; re-run."; exit 1; }
