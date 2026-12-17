#!/usr/bin/env bash
# infra/provision.sh - create-or-reuse the Smart Hospital Azure resources INSIDE the existing resource group.
#
#   bash infra/provision.sh [options]
#
#   --dry-run          print every az command (secrets redacted); makes NO az call at all, changes nothing, writes no files
#   --only a,b         run only these steps (repeatable)          --skip a,b   run everything except these steps
#   --list-steps       print the step names, their provider and what they do, then exit
#   --allow-my-ip      add this machine's public IP to the PostgreSQL firewall (needed to create DB roles from here and for local runs)
#   --suffix XYZ       second deployment inside the same group (spec T10 deviation): new suffix, all names re-derived,
#                      the AOAI account and the storage account are still reused; endpoints go to .env.generated.XYZ
#   -h | --help
#
# Constraints this script is built around (shared subscription, human is Owner on the group only):
#   - it NEVER creates or deletes a resource group and never runs a state-changing command at subscription scope
#   - every resource it creates is tagged project=smarthospital owner=$AZ_OWNER_TAG deployment=$AZ_SUFFIX (teardown.sh keys on these)
#   - the existing Azure OpenAI/Foundry account and storage account are reused and never tagged or modified beyond
#     model deployments (only when missing) and storage containers (only when missing)
#   - Microsoft.ServiceBus and Microsoft.ApiManagement may be unregistered: the dependent steps print BLOCKED plus the exact
#     admin instruction, everything else continues
# Needs: az login (Owner on the group), openssl; psql or the az rdbms-connect extension for the PostgreSQL roles.
# Reads .env (never printed). Writes AZ_SUFFIX to .env once; non-secret endpoints and DATABASE_URL_* to .env.generated.
# Secrets (passwords, keys) are generated and written straight into Key Vault; they are never printed.
set -euo pipefail
# shellcheck source=infra/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

STEPS=(providers-check identities keyvault log-analytics app-insights acr container-apps-env postgres service-bus storage ai-search aoai apim role-assignments budget action-group summary)
declare -A STEP_DESC=(
  [providers-check]="check resource providers are registered (ServiceBus + ApiManagement missing => dependent steps BLOCKED)"
  [identities]="26 user-assigned managed identities (25 components + migrate)"
  [keyvault]="Key Vault (RBAC), Secrets Officer for the signed-in user, generated app secrets (jwt, gateway key, hmac, client secrets)"
  [log-analytics]="Log Analytics workspace (30 days, daily cap)"
  [app-insights]="workspace-based Application Insights + secret appinsights-cs"
  [acr]="Container Registry (Basic)"
  [container-apps-env]="Container Apps environment logging to the workspace"
  [postgres]="PostgreSQL Flexible Server (Burstable, v16), 11 databases + 11 roles, passwords and URLs in Key Vault"
  [service-bus]="Service Bus Standard namespace, 7 topics, 26 subscriptions with SQL filters, dead-letter and TTL settings"
  [storage]="reuse AZ_STORAGE_NAME if it exists (else create), create blob containers"
  [ai-search]="AI Search service (AZ_SEARCH_SKU, default free); the index is created later by the rag stage"
  [aoai]="REUSE the Azure OpenAI/AIServices account; create the chat and embedding deployments only if missing"
  [apim]="API Management Consumption (BLOCKED when the provider is unregistered; creation can take long)"
  [role-assignments]="every least-privilege role of context/01 section 5.2, each at the scope of the specific resource"
  [budget]="monthly budget on the group filtered by our tag, 80 and 100 percent alerts"
  [action-group]="action group: e-mail (ALERT_EMAIL) and optional Teams webhook"
  [summary]="table of step results and tagged resources"
)

# ---------------------------------------------------------------- arguments
ONLY=""; SKIP=""; ALLOW_IP=""; NEW_SUFFIX=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --only) ONLY="${ONLY:+$ONLY,}${2:?--only needs a step name}"; shift ;;
    --skip) SKIP="${SKIP:+$SKIP,}${2:?--skip needs a step name}"; shift ;;
    --list-steps) for s in "${STEPS[@]}"; do printf '%-18s %-34s %s\n' "$s" "${STEP_PROVIDER[$s]:--}" "${STEP_DESC[$s]}"; done; exit 0 ;;
    --allow-my-ip) ALLOW_IP=1 ;;
    --suffix) NEW_SUFFIX="${2:?--suffix needs a value}"; shift ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac; shift
done
export DRY
for s in ${ONLY//,/ } ${SKIP//,/ }; do
  [ -n "${STEP_DESC[$s]:-}" ] || { echo "unknown step: $s (see --list-steps)" >&2; exit 2; }
done

secure_tmpdir
load_env_file "$ENV_FILE"
require_env AZ_PREFIX AZ_LOCATION AZ_RESOURCE_GROUP AZ_OWNER_TAG
SUFFIX_GENERATED=""
if [ -n "$NEW_SUFFIX" ]; then
  AZ_SUFFIX="$NEW_SUFFIX"; GEN_FILE="$GEN_FILE.$NEW_SUFFIX"
  for v in AZ_ACR_NAME AZ_LAW_NAME AZ_APPI_NAME AZ_CAE_NAME AZ_PG_NAME AZ_SERVICEBUS_NAME AZ_KEYVAULT_NAME AZ_APIM_NAME AZ_SEARCH_NAME \
           AZ_ACTION_GROUP_NAME AZ_BUDGET_NAME AZ_IDENTITY_PREFIX AZ_APP_PREFIX; do unset "$v"; done   # AOAI + storage are reused
elif [ -z "${AZ_SUFFIX:-}" ]; then
  AZ_SUFFIX="$(printf '%04x' $((RANDOM % 65536)))"; SUFFIX_GENERATED=1
fi
export AZ_SUFFIX
derive_names
build_tags
SB_MIN_PROVIDER_NOTE="Service Bus and API Management providers need a subscription admin"

# ---------------------------------------------------------------- step plumbing
winpath() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }   # az / psql are Windows programs under Git Bash
note()    { printf '%s' "$*" > "$TMPD/note"; }
skip()    { note "$*"; exit 20; }
blocked() { note "$*"; exit 30; }
guard() { # guard STEP : BLOCKED when the provider of the step is not registered
  local p="${STEP_PROVIDER[$1]:-}"
  [ -z "$p" ] && return 0
  provider_ok "$p" || blocked "$(provider_msg "$p")"
}
want_step() {
  local s="$1"
  if [ -n "$ONLY" ]; then case ",$ONLY," in *",$s,"*) ;; *) return 1 ;; esac; fi
  return 0
}
skipped_step() { case ",$SKIP," in *",$1,"*) return 0 ;; esac; return 1; }
run_step() {
  local s="$1" rc label nt
  want_step "$s" || return 0
  if skipped_step "$s"; then printf '%-8s %-18s %s\n' SKIP "$s" "(--skip)"; printf '%s\tSKIP\t--skip\n' "$s" >> "$TMPD/results"; return 0; fi
  say ""; say "== $s: ${STEP_DESC[$s]}"
  : > "$TMPD/note"
  set +e; ( set -e; "step_${s//-/_}" ); rc=$?; set -e
  case "$rc" in 0) label=PASS ;; 20) label=SKIP ;; 30) label=BLOCKED ;; *) label=FAIL ;; esac
  nt="$(cat "$TMPD/note" 2>/dev/null || true)"
  printf '%-8s %-18s %s\n' "$label" "$s" "$nt"
  printf '%s\t%s\t%s\n' "$s" "$label" "$nt" >> "$TMPD/results"
  [ "$label" = FAIL ] && FAILED=1
  return 0
}

# ---------------------------------------------------------------- resource ids (built from names, no lookups needed)
SUB_ID=""; RG="$AZ_RESOURCE_GROUP"
init_ids() {
  SUB_ID="$(sub_id)"
  RG_BASE="/subscriptions/$SUB_ID/resourceGroups/$RG/providers"
  ACR_ID="$RG_BASE/Microsoft.ContainerRegistry/registries/$AZ_ACR_NAME"
  KV_ID="$RG_BASE/Microsoft.KeyVault/vaults/$AZ_KEYVAULT_NAME"
  LAW_ID="$RG_BASE/Microsoft.OperationalInsights/workspaces/$AZ_LAW_NAME"
  SB_ID="$RG_BASE/Microsoft.ServiceBus/namespaces/$AZ_SERVICEBUS_NAME"
  SRCH_ID="$RG_BASE/Microsoft.Search/searchServices/$AZ_SEARCH_NAME"
  AOAI_ID="/subscriptions/$SUB_ID/resourceGroups/$AZ_AOAI_RG/providers/Microsoft.CognitiveServices/accounts/$AZ_AOAI_NAME"
  STG_ID="/subscriptions/$SUB_ID/resourceGroups/${AZ_STORAGE_RG:-$RG}/providers/Microsoft.Storage/storageAccounts/$AZ_STORAGE_NAME"
}

# ---------------------------------------------------------------- Key Vault helpers (values never printed)
kv_has() { azexists keyvault secret show --vault-name "$AZ_KEYVAULT_NAME" -n "$1"; }
kv_get() { az keyvault secret show --vault-name "$AZ_KEYVAULT_NAME" -n "$1" --query value -o tsv --only-show-errors | tr -d '\r'; }  # capture into a variable only
kv_put_file() { azx_retry 8 15 keyvault secret set --vault-name "$AZ_KEYVAULT_NAME" -n "$1" --file "$(winpath "$2")" --encoding utf-8 -o none --only-show-errors; }
kv_put_value() { # kv_put_value NAME VALUE (value goes through a 700 temp file, not the command line)
  local f="$TMPD/sec.val"
  if [ -n "$DRY" ]; then say "+ store value -> Key Vault secret $1"; return 0; fi
  printf '%s' "$2" > "$f"; kv_put_file "$1" "$f"; rm -f "$f"
}
kv_ensure() { # kv_ensure NAME random|rsa : create the secret only when it does not exist (never rotates)
  local name="$1" kind="${2:-random}" f="$TMPD/sec.gen"
  if kv_has "$name"; then say "  secret exists: $name"; return 0; fi
  if [ -n "$DRY" ]; then say "+ generate $kind secret -> Key Vault secret $name"; return 0; fi
  if [ "$kind" = rsa ]; then openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$f" 2>/dev/null
  else printf '%s' "$(gen_secret 40)" > "$f"; fi
  kv_put_file "$name" "$f"; rm -f "$f"; say "  secret created: $name"
}

# ---------------------------------------------------------------- role assignment helpers
ra_cache_file() { printf '%s/ra_%s' "$TMPD" "$(printf '%s' "$1" | cksum | cut -d' ' -f1)"; }
ra_has() { # ra_has SCOPE PRINCIPAL_ID ROLE
  local f; f="$(ra_cache_file "$1")"
  if [ ! -f "$f" ]; then
    if [ -n "$DRY" ]; then : > "$f"
    else az role assignment list --scope "$1" --query "[].join(' ', [principalId, roleDefinitionName])" -o tsv --only-show-errors 2>/dev/null | tr -d '\r' > "$f" || true; fi
  fi
  grep -Fxq "$2 $3" "$f"
}
GRANTED=0; GRANT_EXISTING=0
grant() { # grant SCOPE PRINCIPAL_ID TYPE ROLE  (TYPE User|ServicePrincipal); skips when already present
  if ra_has "$1" "$2" "$4"; then GRANT_EXISTING=$((GRANT_EXISTING + 1)); return 0; fi
  azx_retry 4 10 role assignment create --assignee-object-id "$2" --assignee-principal-type "$3" --role "$4" --scope "$1" -o none --only-show-errors
  GRANTED=$((GRANTED + 1))
}
dev_principal() { # sets DEV_OID / DEV_TYPE for the signed-in az user (override with AZ_DEV_OBJECT_ID / AZ_DEV_PRINCIPAL_TYPE)
  DEV_TYPE="${AZ_DEV_PRINCIPAL_TYPE:-User}"
  DEV_OID="${AZ_DEV_OBJECT_ID:-$(azq_or "<signed-in-user-object-id>" ad signed-in-user show --query id -o tsv || true)}"
  [ -n "$DEV_OID" ]
}
IDENT_FILE=""
load_identities() { # fills $TMPD/idents (name TAB principalId) for our identities
  IDENT_FILE="$TMPD/idents"
  if [ -n "$DRY" ]; then : > "$IDENT_FILE"; return 0; fi
  az identity list -g "$RG" --query "[?starts_with(name, '${AZ_IDENTITY_PREFIX}-')].[name,principalId]" -o tsv --only-show-errors | tr -d '\r' > "$IDENT_FILE"
}
ident_pid() { # ident_pid COMPONENT -> principal id (DRY: placeholder); empty + nonzero when missing
  local p
  if [ -n "$DRY" ]; then printf '<principal:%s>' "$1"; return 0; fi
  p="$(awk -F'\t' -v n="${AZ_IDENTITY_PREFIX}-$1" '$1==n {print $2}' "$IDENT_FILE")"
  [ -n "$p" ] && printf '%s' "$p"
}

# ---------------------------------------------------------------- PostgreSQL helpers
pg_host() { printf '%s.postgres.database.azure.com' "$AZ_PG_NAME"; }
PG_PW=""
pg_exec() { # pg_exec DB SQLFILE  (admin password in $PG_PW; psql preferred, az rdbms-connect fallback)
  local db="$1" f="$2"
  if [ -n "$DRY" ]; then say "+ psql -h $(pg_host) -U $PG_ADMIN_USER -d $db -f <sql: redacted>"; return 0; fi
  if command -v psql >/dev/null 2>&1; then
    PGPASSWORD="$PG_PW" PGSSLMODE=require psql -h "$(pg_host)" -p 5432 -U "$PG_ADMIN_USER" -d "$db" -v ON_ERROR_STOP=1 -q -f "$(winpath "$f")" >/dev/null
  else
    az postgres flexible-server execute -n "$AZ_PG_NAME" -u "$PG_ADMIN_USER" -p "$PG_PW" -d "$db" --file-path "$(winpath "$f")" --only-show-errors -o none
  fi
}
my_public_ip() { curl -fsS --max-time 10 https://api.ipify.org 2>/dev/null || curl -fsS --max-time 10 https://ifconfig.me 2>/dev/null; }

# ================================================================= steps (one function each; exit 0 PASS, 20 SKIP, 30 BLOCKED, other FAIL)
step_providers_check() {
  local p s st bad=()
  for p in "${PROVIDERS_REQUIRED[@]}"; do
    st="$(provider_state "$p")"
    if [ "$st" = Registered ]; then say "  ok       $p"; else say "  MISSING  $p ($st)"; bad+=("$p"); fi
  done
  [ -n "$DRY" ] && say "  (dry-run: providers are assumed registered, no call made)"
  if [ "${#bad[@]}" -gt 0 ]; then
    for p in "${bad[@]}"; do say "  ACTION: ask a subscription admin to run: az provider register -n $p   (then re-run provision.sh)"; done
    for p in "${bad[@]}"; do
      for s in "${!STEP_PROVIDER[@]}"; do [ "${STEP_PROVIDER[$s]}" = "$p" ] && say "  BLOCKED later: $s (needs $p)"; done
    done
    note "unregistered: ${bad[*]}; dependent steps will print BLOCKED, the rest continue"
    case " ${bad[*]} " in *" Microsoft.ServiceBus "*|*" Microsoft.ApiManagement "*) ;; *) exit 1 ;; esac   # any other missing provider is a hard FAIL
    exit 30
  fi
  note "all required providers registered"
}

step_identities() {
  guard identities
  local n made=0 have="$TMPD/have_ids"
  if [ -n "$DRY" ]; then : > "$have"; else az identity list -g "$RG" --query "[].name" -o tsv --only-show-errors | tr -d '\r' > "$have"; fi
  for n in "${IDENTITY_NAMES[@]}"; do
    if grep -Fxq "${AZ_IDENTITY_PREFIX}-$n" "$have"; then continue; fi
    azx identity create -g "$RG" -n "${AZ_IDENTITY_PREFIX}-$n" -l "$AZ_LOCATION" --tags "${TAGS[@]}" -o none --only-show-errors
    made=$((made + 1))
  done
  note "${#IDENTITY_NAMES[@]} identities named ${AZ_IDENTITY_PREFIX}-<component>, created $made"
}

step_keyvault() {
  guard keyvault
  local n
  if azexists keyvault show -g "$RG" -n "$AZ_KEYVAULT_NAME"; then say "  reuse Key Vault $AZ_KEYVAULT_NAME"
  else
    azx keyvault create -g "$RG" -n "$AZ_KEYVAULT_NAME" -l "$AZ_LOCATION" --enable-rbac-authorization true --retention-days 7 --tags "${TAGS[@]}" -o none --only-show-errors \
      || { note "create failed; if the name is soft-deleted purge it: az keyvault purge --name $AZ_KEYVAULT_NAME"; exit 1; }
  fi
  init_ids
  if dev_principal; then
    grant "$KV_ID" "$DEV_OID" "$DEV_TYPE" "Key Vault Secrets Officer"
  else
    note "cannot resolve the signed-in user object id; set AZ_DEV_OBJECT_ID and re-run"; exit 1
  fi
  gen_set KEYVAULT_URL "https://${AZ_KEYVAULT_NAME}.vault.azure.net/"
  kv_ensure gateway-shared-key random
  kv_ensure patient-ref-hmac-key random
  kv_ensure jwt-private-key rsa
  for n in "${CLIENT_SECRET_COMPONENTS[@]}"; do kv_ensure "${n}-client-secret" random; done
  if [ -n "${AOAI_API_KEY:-}" ]; then
    if kv_has aoai-api-key; then say "  secret exists: aoai-api-key"; else kv_put_value aoai-api-key "$AOAI_API_KEY"; fi
  fi
  if [ -n "${TEAMS_WEBHOOK_URL:-}" ]; then
    if kv_has teams-webhook; then say "  secret exists: teams-webhook"; else kv_put_value teams-webhook "$TEAMS_WEBHOOK_URL"; fi
  fi
  note "Key Vault $AZ_KEYVAULT_NAME ready (RBAC); secret values never printed"
}

step_log_analytics() {
  guard log-analytics
  if azexists monitor log-analytics workspace show -g "$RG" -n "$AZ_LAW_NAME"; then say "  reuse workspace $AZ_LAW_NAME"
  else azx monitor log-analytics workspace create -g "$RG" -n "$AZ_LAW_NAME" -l "$AZ_LOCATION" --retention-time 30 --quota "$AZ_LAW_DAILY_CAP_GB" --tags "${TAGS[@]}" -o none --only-show-errors
  fi
  gen_set LAW_WORKSPACE_ID "$(azq_or '' monitor log-analytics workspace show -g "$RG" -n "$AZ_LAW_NAME" --query customerId -o tsv)"
  note "workspace $AZ_LAW_NAME (30 days, cap ${AZ_LAW_DAILY_CAP_GB} GB/day)"
}

step_app_insights() {
  guard app-insights
  init_ids
  if azexists monitor app-insights component show -g "$RG" -a "$AZ_APPI_NAME"; then say "  reuse Application Insights $AZ_APPI_NAME"
  else azx monitor app-insights component create -g "$RG" -a "$AZ_APPI_NAME" -l "$AZ_LOCATION" --kind web --application-type web --workspace "$LAW_ID" --tags "${TAGS[@]}" -o none --only-show-errors
  fi
  if kv_has appinsights-cs; then say "  secret exists: appinsights-cs"
  elif [ -n "$DRY" ]; then say "+ store connection string -> Key Vault secret appinsights-cs"
  else
    kv_put_value appinsights-cs "$(az monitor app-insights component show -g "$RG" -a "$AZ_APPI_NAME" --query connectionString -o tsv --only-show-errors | tr -d '\r')"
  fi
  note "Application Insights $AZ_APPI_NAME (workspace-based), connection string in Key Vault appinsights-cs"
}

step_acr() {
  guard acr
  if azexists acr show -g "$RG" -n "$AZ_ACR_NAME"; then say "  reuse registry $AZ_ACR_NAME"
  else azx acr create -g "$RG" -n "$AZ_ACR_NAME" -l "$AZ_LOCATION" --sku Basic --tags "${TAGS[@]}" -o none --only-show-errors
  fi
  gen_set ACR_LOGIN_SERVER "${AZ_ACR_NAME}.azurecr.io"
  note "registry ${AZ_ACR_NAME}.azurecr.io (Basic)"
}

step_container_apps_env() {
  guard container-apps-env
  local wid wkey
  if azexists containerapp env show -g "$RG" -n "$AZ_CAE_NAME"; then say "  reuse environment $AZ_CAE_NAME"
  else
    wid="$(azq_or '<law-customer-id>' monitor log-analytics workspace show -g "$RG" -n "$AZ_LAW_NAME" --query customerId -o tsv)"
    wkey="$(azq_or '<law-shared-key>' monitor log-analytics workspace get-shared-keys -g "$RG" -n "$AZ_LAW_NAME" --query primarySharedKey -o tsv)"
    [ -n "$wid" ] && [ -n "$wkey" ] || { note "Log Analytics workspace $AZ_LAW_NAME not found: run step log-analytics first"; exit 1; }
    azx containerapp env create -g "$RG" -n "$AZ_CAE_NAME" -l "$AZ_LOCATION" --logs-destination log-analytics --logs-workspace-id "$wid" --logs-workspace-key "$wkey" --tags "${TAGS[@]}" -o none --only-show-errors
  fi
  gen_set AZ_CAE_NAME "$AZ_CAE_NAME"
  note "Container Apps environment $AZ_CAE_NAME (container apps and the migrate job must be created with the same tags by scripts/deploy.sh)"
}

step_postgres() {
  guard postgres
  local key db role pw url hy f ip
  # admin password: generated once, lives only in Key Vault
  azexists keyvault show -g "$RG" -n "$AZ_KEYVAULT_NAME" || [ -n "$DRY" ] || { note "Key Vault $AZ_KEYVAULT_NAME missing: run step keyvault first"; exit 1; }
  kv_ensure pg-admin-password random
  if azexists postgres flexible-server show -g "$RG" -n "$AZ_PG_NAME"; then say "  reuse server $AZ_PG_NAME"
  else
    [ -n "$DRY" ] && PG_PW="<admin-password-from-key-vault>" || PG_PW="$(kv_get pg-admin-password)"
    azx postgres flexible-server create -g "$RG" -n "$AZ_PG_NAME" -l "$AZ_LOCATION" --tier Burstable --sku-name "$AZ_PG_SKU" --version "$AZ_PG_VERSION" \
        --storage-size "$AZ_PG_STORAGE_GB" --admin-user "$PG_ADMIN_USER" --admin-password "$PG_PW" --public-access 0.0.0.0 --tags "${TAGS[@]}" --yes -o none --only-show-errors
  fi
  # firewall: Azure services always, this machine's IP on request
  if [ -n "$DRY" ] || [ "$(azq_or 0 postgres flexible-server firewall-rule list -g "$RG" -n "$AZ_PG_NAME" --query "[?startIpAddress=='0.0.0.0'] | length(@)" -o tsv)" = "0" ]; then
    azx postgres flexible-server firewall-rule create -g "$RG" -n "$AZ_PG_NAME" --rule-name allow-azure-services --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0 -o none --only-show-errors
  fi
  if [ -n "$ALLOW_IP" ]; then
    ip="$(my_public_ip || true)"; [ -n "$DRY" ] && ip="<my-public-ip>"
    [ -n "$ip" ] || { note "could not detect the public IP"; exit 1; }
    azx postgres flexible-server firewall-rule create -g "$RG" -n "$AZ_PG_NAME" --rule-name "allow-my-ip-${AZ_SUFFIX}" --start-ip-address "$ip" --end-ip-address "$ip" -o none --only-show-errors
  fi
  # one database + one login role per service
  [ -n "$DRY" ] && PG_PW="<admin-password-from-key-vault>" || PG_PW="$(kv_get pg-admin-password)"
  for key in "${DB_KEYS[@]}"; do
    db="$key"; role="${key}_app"; hy="${key//_/-}"
    azexists postgres flexible-server db show -g "$RG" -s "$AZ_PG_NAME" -d "$db" || azx postgres flexible-server db create -g "$RG" -s "$AZ_PG_NAME" -d "$db" -o none --only-show-errors
    kv_ensure "${hy}-db-password" random
    if [ -n "$DRY" ]; then pw="<db-password>"; else pw="$(kv_get "${hy}-db-password")"; fi
    f="$TMPD/role.sql"
    ( umask 077
      printf '%s\n' "DO \$do\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${role}') THEN CREATE ROLE \"${role}\" LOGIN PASSWORD '${pw}'; ELSE ALTER ROLE \"${role}\" LOGIN PASSWORD '${pw}'; END IF; END \$do\$;" \
        "GRANT \"${role}\" TO \"${PG_ADMIN_USER}\";" "ALTER DATABASE \"${db}\" OWNER TO \"${role}\";" > "$f" )
    pg_exec postgres "$f" || { rm -f "$f"; note "role creation on $(pg_host) failed: rerun with --allow-my-ip (this machine must reach the server), see the error above"; exit 1; }
    rm -f "$f"
    url="postgresql+psycopg://${role}:${pw}@$(pg_host):5432/${db}?sslmode=require"
    if kv_has "${hy}-db-url"; then say "  secret exists: ${hy}-db-url"; else kv_put_value "${hy}-db-url" "$url"; fi
    gen_set "DATABASE_URL_$(printf '%s' "$key" | tr 'a-z' 'A-Z')" "$url"
  done
  gen_set PG_HOST "$(pg_host)"
  note "server $AZ_PG_NAME (v$AZ_PG_VERSION $AZ_PG_SKU), ${#DB_KEYS[@]} databases + roles; passwords/URLs only in Key Vault and .env.generated"
}

step_service_bus() {
  guard service-bus
  local t s c types q expr seen=" " nt=0 ns=0   # c = consumer (unused here, kept for the table shape)
  if azexists servicebus namespace show -g "$RG" -n "$AZ_SERVICEBUS_NAME"; then say "  reuse namespace $AZ_SERVICEBUS_NAME"
  else azx servicebus namespace create -g "$RG" -n "$AZ_SERVICEBUS_NAME" -l "$AZ_LOCATION" --sku Standard --tags "${TAGS[@]}" -o none --only-show-errors
  fi
  while IFS='|' read -r -u 3 t s c types; do
    case "$seen" in *" $t "*) ;; *)
      seen="$seen$t "; nt=$((nt + 1))
      azx servicebus topic create -g "$RG" --namespace-name "$AZ_SERVICEBUS_NAME" -n "$t" --enable-duplicate-detection true --duplicate-detection-history-time-window PT10M \
          --default-message-time-to-live P14D --max-size 1024 -o none --only-show-errors ;;
    esac
    ns=$((ns + 1))
    azx servicebus topic subscription create -g "$RG" --namespace-name "$AZ_SERVICEBUS_NAME" --topic-name "$t" -n "$s" --max-delivery-count "$EVENT_MAX_DELIVERY" \
        --lock-duration PT1M --default-message-time-to-live P14D --enable-dead-lettering-on-message-expiration true --dead-letter-on-filter-exceptions true -o none --only-show-errors
    if [ -n "$DRY" ] || azexists servicebus topic subscription rule show -g "$RG" --namespace-name "$AZ_SERVICEBUS_NAME" --topic-name "$t" --subscription-name "$s" -n '$Default'; then
      azx servicebus topic subscription rule delete -g "$RG" --namespace-name "$AZ_SERVICEBUS_NAME" --topic-name "$t" --subscription-name "$s" -n '$Default' --only-show-errors
    fi
    if [ "$types" = '*' ]; then expr="1=1"; else q="${types//,/\',\'}"; expr="event_type IN ('${q}')"; fi
    azx servicebus topic subscription rule create -g "$RG" --namespace-name "$AZ_SERVICEBUS_NAME" --topic-name "$t" --subscription-name "$s" -n by-type \
        --filter-type SqlFilter --filter-sql-expression "$expr" -o none --only-show-errors
  done 3<<< "$SB_TABLE"
  gen_set SERVICEBUS_NAMESPACE "${AZ_SERVICEBUS_NAME}.servicebus.windows.net"
  note "namespace $AZ_SERVICEBUS_NAME: $nt topics, $ns subscriptions (maxDelivery $EVENT_MAX_DELIVERY, TTL P14D, dead-letter on expiry, rule by-type)"
}

step_storage() {
  guard storage
  local c made="reused"
  if azexists storage account show -g "${AZ_STORAGE_RG:-$RG}" -n "$AZ_STORAGE_NAME"; then say "  reuse storage account $AZ_STORAGE_NAME (not tagged, not modified)"
  else
    azx storage account create -g "$RG" -n "$AZ_STORAGE_NAME" -l "$AZ_LOCATION" --sku Standard_LRS --kind StorageV2 --allow-blob-public-access false --tags "${TAGS[@]}" -o none --only-show-errors
    made="created"
  fi
  for c in ${AZ_STORAGE_CONTAINERS//,/ }; do
    azexists storage container-rm show --storage-account "$AZ_STORAGE_NAME" -g "${AZ_STORAGE_RG:-$RG}" -n "$c" \
      || azx storage container-rm create --storage-account "$AZ_STORAGE_NAME" -g "${AZ_STORAGE_RG:-$RG}" -n "$c" -o none --only-show-errors
  done
  gen_set STORAGE_ACCOUNT_URL "https://${AZ_STORAGE_NAME}.blob.core.windows.net"
  note "storage account $AZ_STORAGE_NAME $made; containers: ${AZ_STORAGE_CONTAINERS}"
}

step_ai_search() {
  guard ai-search
  if azexists search service show -g "$RG" -n "$AZ_SEARCH_NAME"; then say "  reuse search service $AZ_SEARCH_NAME"
  else
    if ! azx search service create -g "$RG" -n "$AZ_SEARCH_NAME" -l "$AZ_LOCATION" --sku "$AZ_SEARCH_SKU" --auth-options aadOrApiKey --aad-auth-failure-mode http401WithBearerChallenge --tags "${TAGS[@]}" -o none --only-show-errors; then
      warn "create with Entra auth failed; retrying with the SKU defaults (key auth only)"
      azx search service create -g "$RG" -n "$AZ_SEARCH_NAME" -l "$AZ_LOCATION" --sku "$AZ_SEARCH_SKU" --tags "${TAGS[@]}" -o none --only-show-errors \
        || { note "search create failed (a subscription allows ONE free search service; set AZ_SEARCH_SKU=basic)"; exit 1; }
    fi
  fi
  gen_set SEARCH_ENDPOINT "https://${AZ_SEARCH_NAME}.search.windows.net"
  note "search service $AZ_SEARCH_NAME sku $AZ_SEARCH_SKU; index ${SEARCH_INDEX:-hospital-kb} is created later by the rag stage"
}

aoai_deployment() { # aoai_deployment NAME MODEL VERSION SKU CAPACITY LABEL
  local dep="$1" model="$2" ver="$3" sku="$4" cap="$5" label="$6"
  [ -n "$dep" ] || { note "$label deployment name variable is empty"; exit 1; }
  if azexists cognitiveservices account deployment show -g "$AZ_AOAI_RG" -n "$AZ_AOAI_NAME" --deployment-name "$dep"; then say "  deployment exists: $dep"; return 0; fi
  if [ -n "$DRY" ]; then model="${model:-<${label}_MODEL>}"; ver="${ver:-<${label}_MODEL_VERSION>}"; fi
  [ -n "$model" ] && [ -n "$ver" ] || { note "deployment $dep is missing and ${label}_MODEL / ${label}_MODEL_VERSION are not set"; exit 1; }
  azx cognitiveservices account deployment create -g "$AZ_AOAI_RG" -n "$AZ_AOAI_NAME" --deployment-name "$dep" --model-name "$model" --model-version "$ver" \
      --model-format OpenAI --sku-name "$sku" --sku-capacity "$cap" -o none --only-show-errors
}
step_aoai() {
  guard aoai
  if azexists cognitiveservices account show -g "$AZ_AOAI_RG" -n "$AZ_AOAI_NAME"; then say "  reuse account $AZ_AOAI_NAME in $AZ_AOAI_RG (not tagged, not modified)"
  else
    say "  account $AZ_AOAI_NAME not found: creating it (AIServices, S0)"
    azx cognitiveservices account create -g "$AZ_AOAI_RG" -n "$AZ_AOAI_NAME" -l "$AZ_LOCATION" --kind AIServices --sku S0 --custom-domain "$AZ_AOAI_NAME" --tags "${TAGS[@]}" --yes -o none --only-show-errors
  fi
  aoai_deployment "${CHAT_DEPLOYMENT:-}" "${CHAT_MODEL:-}" "${CHAT_MODEL_VERSION:-}" "${CHAT_SKU:-Standard}" "${CHAT_CAPACITY:-30}" CHAT
  aoai_deployment "${EMBED_DEPLOYMENT:-}" "${EMBED_MODEL:-}" "${EMBED_MODEL_VERSION:-}" "${EMBED_SKU:-Standard}" "${EMBED_CAPACITY:-30}" EMBED
  note "account $AZ_AOAI_NAME; deployments ${CHAT_DEPLOYMENT:-?} and ${EMBED_DEPLOYMENT:-?} verified"
}

step_apim() {
  guard apim
  [ -n "${AZ_APIM_PUBLISHER_EMAIL:-}" ] && [ -n "${AZ_APIM_PUBLISHER_NAME:-}" ] || { note "set AZ_APIM_PUBLISHER_EMAIL and AZ_APIM_PUBLISHER_NAME"; exit 1; }
  if azexists apim show -g "$RG" -n "$AZ_APIM_NAME"; then say "  reuse API Management $AZ_APIM_NAME"
  else
    say "  creating API Management (Consumption); this can take several minutes"
    azx apim create -g "$RG" -n "$AZ_APIM_NAME" -l "$AZ_LOCATION" --publisher-email "$AZ_APIM_PUBLISHER_EMAIL" --publisher-name "$AZ_APIM_PUBLISHER_NAME" \
        --sku-name Consumption --enable-managed-identity true --tags "${TAGS[@]}" -o none --only-show-errors
  fi
  gen_set GATEWAY_URL "https://${AZ_APIM_NAME}.azure-api.net"
  note "API Management $AZ_APIM_NAME (Consumption, system identity); APIs and policies come from infra/apim/deploy_apim.sh"
}

step_role_assignments() {
  guard role-assignments
  init_ids; load_identities
  local MISS=() NOTES=() c t s cons pid apim_pid sb_ok="" apim_ok="" gone
  gc() { # gc ROLE SCOPE component... : grant a role to component identities
    local role="$1" scope="$2" comp; shift 2
    for comp in "$@"; do
      pid="$(ident_pid "$comp")" || { MISS+=("$comp"); continue; }
      grant "$scope" "$pid" ServicePrincipal "$role"
    done
  }
  need() { # need LABEL az-show-args : record a missing scope resource (not in DRY)
    local label="$1"; shift; [ -n "$DRY" ] && return 0
    azexists "$@" || { NOTES+=("missing $label: run its step first"); return 1; }
  }
  need "container registry" acr show -g "$RG" -n "$AZ_ACR_NAME" || true
  need "key vault" keyvault show -g "$RG" -n "$AZ_KEYVAULT_NAME" || true
  need "log analytics workspace" monitor log-analytics workspace show -g "$RG" -n "$AZ_LAW_NAME" || true
  need "search service" search service show -g "$RG" -n "$AZ_SEARCH_NAME" || true
  need "openai account" cognitiveservices account show -g "$AZ_AOAI_RG" -n "$AZ_AOAI_NAME" || true
  need "storage account" storage account show -g "${AZ_STORAGE_RG:-$RG}" -n "$AZ_STORAGE_NAME" || true
  if provider_ok Microsoft.ServiceBus; then need "service bus namespace" servicebus namespace show -g "$RG" -n "$AZ_SERVICEBUS_NAME" && sb_ok=1 || true
  else NOTES+=("service bus roles skipped: $(provider_msg Microsoft.ServiceBus)"); fi
  if provider_ok Microsoft.ApiManagement; then need "api management" apim show -g "$RG" -n "$AZ_APIM_NAME" && apim_ok=1 || true
  else NOTES+=("apim role skipped: $(provider_msg Microsoft.ApiManagement)"); fi
  [ -n "$DRY" ] && { sb_ok=1; apim_ok=1; }
  if [ "${#NOTES[@]}" -gt 0 ] && [ -z "$DRY" ]; then
    for gone in "${NOTES[@]}"; do case "$gone" in missing*) say "  $gone" ;; esac; done
  fi

  # all 25 component identities + migrate: AcrPull on the registry, Key Vault Secrets User on the vault
  gc AcrPull "$ACR_ID" "${IDENTITY_NAMES[@]}"
  gc "Key Vault Secrets User" "$KV_ID" "${IDENTITY_NAMES[@]}"
  # Service Bus: senders on their own topic, receivers on each subscription they own
  if [ -n "$sb_ok" ]; then
    while IFS='|' read -r -u 3 t c; do gc "Azure Service Bus Data Sender" "$SB_ID/topics/$t" "$c"; done 3<<< "$SB_SENDERS"
    while IFS='|' read -r -u 3 t s cons _; do gc "Azure Service Bus Data Receiver" "$SB_ID/topics/$t/subscriptions/$s" "$cons"; done 3<<< "$SB_TABLE"
  fi
  # data stores
  gc "Storage Blob Data Contributor" "$STG_ID/blobServices/default/containers/${INVOICE_CONTAINER:-invoices}" billing-service
  gc "Cognitive Services OpenAI User" "$AOAI_ID" orchestrator "${AGENTS[@]}"
  gc "Search Index Data Reader" "$SRCH_ID" concierge-agent triage-agent lab-results-agent pharmacy-safety-agent billing-insurance-agent
  gc "Log Analytics Reader" "$LAW_ID" operations-metrics-mcp
  # APIM system identity reads the gateway key from Key Vault
  if [ -n "$apim_ok" ]; then
    apim_pid="$(azq_or '<apim-principal>' apim show -g "$RG" -n "$AZ_APIM_NAME" --query identity.principalId -o tsv || true)"
    [ -n "$apim_pid" ] && grant "$KV_ID" "$apim_pid" ServicePrincipal "Key Vault Secrets User" || NOTES+=("apim has no system identity yet")
  fi
  # the developer (signed-in az user): every plane the local runs and scripts touch
  if dev_principal; then
    grant "$STG_ID/blobServices/default/containers/${INVOICE_CONTAINER:-invoices}" "$DEV_OID" "$DEV_TYPE" "Storage Blob Data Contributor"
    grant "$SRCH_ID" "$DEV_OID" "$DEV_TYPE" "Search Index Data Contributor"
    grant "$SRCH_ID" "$DEV_OID" "$DEV_TYPE" "Search Service Contributor"
    grant "$AOAI_ID" "$DEV_OID" "$DEV_TYPE" "Cognitive Services OpenAI User"
    grant "$LAW_ID" "$DEV_OID" "$DEV_TYPE" "Log Analytics Reader"
    grant "$ACR_ID" "$DEV_OID" "$DEV_TYPE" "AcrPush"
    grant "$KV_ID" "$DEV_OID" "$DEV_TYPE" "Key Vault Secrets Officer"
    [ -n "$sb_ok" ] && grant "$SB_ID" "$DEV_OID" "$DEV_TYPE" "Azure Service Bus Data Owner"
  else NOTES+=("developer roles skipped: set AZ_DEV_OBJECT_ID"); fi
  # CI principal (optional): AcrPush on the registry; Contributor on the SHARED group only when explicitly requested
  if [ -n "${AZ_CI_PRINCIPAL_ID:-}" ]; then
    grant "$ACR_ID" "$AZ_CI_PRINCIPAL_ID" ServicePrincipal AcrPush
    if [ "${AZ_CI_CONTRIBUTOR_ON_RG:-}" = "true" ]; then grant "/subscriptions/$SUB_ID/resourceGroups/$RG" "$AZ_CI_PRINCIPAL_ID" ServicePrincipal Contributor
    else NOTES+=("CI Contributor on group $RG not granted (shared group); set AZ_CI_CONTRIBUTOR_ON_RG=true to allow"); fi
  fi
  if [ "${#MISS[@]}" -gt 0 ]; then note "identities missing (run step identities): $(printf '%s ' "${MISS[@]}" | tr ' ' '\n' | sort -u | tr '\n' ' ')"; exit 1; fi
  if [ -n "$DRY" ]; then note "role assignments planned (see commands above)"
  else
    if [ "${#NOTES[@]}" -gt 0 ]; then note "created $GRANTED, existing $GRANT_EXISTING; ${NOTES[*]}"; else note "created $GRANTED, already present $GRANT_EXISTING"; fi
    case " ${NOTES[*]:-} " in *missing*) exit 1 ;; esac
  fi
}

step_budget() {
  guard budget
  [ -n "${AZ_BUDGET_EMAIL:-}" ] || skip "AZ_BUDGET_EMAIL is empty"
  local sub url body start end
  sub="$(sub_id)"
  url="https://management.azure.com/subscriptions/${sub}/resourceGroups/${RG}/providers/Microsoft.Consumption/budgets/${AZ_BUDGET_NAME}?api-version=2023-05-01"
  start="$(date -u +%Y-%m-01T00:00:00Z)"; end="$(( $(date -u +%Y) + 5 ))-12-31T00:00:00Z"
  body="$TMPD/budget.json"
  cat > "$body" <<JSON
{"properties":{"category":"Cost","amount":${AZ_BUDGET_AMOUNT},"timeGrain":"Monthly",
 "timePeriod":{"startDate":"${start}","endDate":"${end}"},
 "filter":{"tags":{"name":"project","operator":"In","values":["${PROJECT_TAG_VALUE}"]}},
 "notifications":{
  "actual_80_percent":{"enabled":true,"operator":"GreaterThan","threshold":80,"thresholdType":"Actual","contactEmails":["${AZ_BUDGET_EMAIL}"]},
  "actual_100_percent":{"enabled":true,"operator":"GreaterThan","threshold":100,"thresholdType":"Actual","contactEmails":["${AZ_BUDGET_EMAIL}"]}}}}
JSON
  # a budget on the shared group, filtered to our tag; budgets are not taggable resources: teardown deletes it by name
  if azexists rest --method get --url "$url"; then say "  budget $AZ_BUDGET_NAME exists: updating"; fi
  if ! azx rest --method put --url "$url" --body "@$(winpath "$body")" -o none --only-show-errors; then
    skip "budget not created (this tenant/role may not allow budgets on the group); create it in the portal or ask an admin"
  fi
  note "budget $AZ_BUDGET_NAME ${AZ_BUDGET_AMOUNT} per month, alerts at 80 and 100 percent to the configured e-mail"
}

step_action_group() {
  guard action-group
  [ -n "${ALERT_EMAIL:-}" ] || skip "ALERT_EMAIL (or AZ_ALERT_EMAIL) is empty: action group not created"
  local args=(--action email oncall "$ALERT_EMAIL") short="${AZ_PREFIX:0:8}ag" hook=no
  if [ -n "${TEAMS_WEBHOOK_URL:-}" ]; then args+=(--action webhook teams "$TEAMS_WEBHOOK_URL" usecommonalertschema); hook=yes; fi
  azexists monitor action-group show -g "$RG" -n "$AZ_ACTION_GROUP_NAME" && say "  action group exists: updating in place"
  azx monitor action-group create -g "$RG" -n "$AZ_ACTION_GROUP_NAME" --short-name "$short" "${args[@]}" --tags "${TAGS[@]}" -o none --only-show-errors
  gen_set AZ_ACTION_GROUP_NAME "$AZ_ACTION_GROUP_NAME"
  note "action group $AZ_ACTION_GROUP_NAME (email yes, webhook $hook)"
}

step_summary() {
  say "  step results of this run:"
  [ -s "$TMPD/results" ] && awk -F'\t' '{printf "    %-8s %-18s %s\n", $2, $1, $3}' "$TMPD/results"
  if [ -n "$DRY" ]; then say "  (dry-run: no resource listing)"; note "dry-run only, nothing created"; return 0; fi
  say "  resources tagged project=$PROJECT_TAG_VALUE deployment=$AZ_SUFFIX in $RG:"
  az resource list -g "$RG" --query "[?tags.project=='${PROJECT_TAG_VALUE}' && tags.deployment=='${AZ_SUFFIX}'].{name:name, type:type, location:location}" -o table --only-show-errors | tr -d '\r' | sed 's/^/    /'
  say "  endpoints and DATABASE_URL_* were written to ${GEN_FILE##*/} (gitignored; contains secrets)"
  note "see table above"
}

# ================================================================= main
FAILED=""
: > "$TMPD/results"
say "# Smart Hospital provisioning: group=$RG location=$AZ_LOCATION prefix=$AZ_PREFIX suffix=$AZ_SUFFIX owner-tag=$AZ_OWNER_TAG ${DRY:+(DRY RUN: no az calls, nothing changed)}"
[ -n "$SUFFIX_GENERATED" ] && { if [ -n "$DRY" ]; then say "# AZ_SUFFIX not set: using a throw-away suffix for this dry run"; else say "# AZ_SUFFIX generated once and saved to ${ENV_FILE##*/}"; upsert_file_var "$ENV_FILE" AZ_SUFFIX "$AZ_SUFFIX"; fi; }
az_login_check
for v in AZ_ACR_NAME AZ_LAW_NAME AZ_APPI_NAME AZ_CAE_NAME AZ_PG_NAME AZ_SERVICEBUS_NAME AZ_STORAGE_NAME AZ_KEYVAULT_NAME AZ_APIM_NAME AZ_AOAI_NAME \
         AZ_SEARCH_NAME AZ_ACTION_GROUP_NAME AZ_BUDGET_NAME AZ_IDENTITY_PREFIX AZ_APP_PREFIX AZ_SUFFIX AZ_RESOURCE_GROUP AZ_LOCATION; do
  gen_set "$v" "${!v}"
done
if [ -z "$DRY" ] && ! command -v openssl >/dev/null 2>&1; then die "openssl is required (secret generation)"; fi
for s in "${STEPS[@]}"; do run_step "$s"; done
say ""
if [ -n "$FAILED" ]; then say "RESULT: one or more steps FAILED (BLOCKED steps need an admin, see messages). Re-run is safe: every step is create-or-reuse."; exit 1; fi
say "RESULT: done (BLOCKED or SKIP lines, if any, are expected gaps, see messages)."
