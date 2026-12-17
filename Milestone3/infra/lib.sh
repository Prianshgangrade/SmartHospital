#!/usr/bin/env bash
# infra/lib.sh - shared helpers for infra/provision.sh and infra/teardown.sh (sourced, never run directly).
#
# Rules this file enforces for every caller:
#   - values from .env are loaded line by line and never echoed
#   - every az command that changes state goes through azx (prints redacted command, honours DRY)
#   - read-only az commands go through azq / azexists (dry-run makes NO az call at all, so it works logged out)
#   - every resource name is derived from AZ_PREFIX + role + AZ_SUFFIX unless an explicit AZ_*_NAME is set
#   - nothing here creates or deletes a resource group
# shellcheck shell=bash
[ -n "${_SHM3_LIB:-}" ] && return 0
_SHM3_LIB=1

export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'          # Git Bash must not rewrite /subscriptions/... arguments
export AZURE_EXTENSION_USE_DYNAMIC_INSTALL=yes_without_prompt AZURE_EXTENSION_RUN_AFTER_DYNAMIC_INSTALL=true
export AZURE_CORE_COLLECT_TELEMETRY=false PYTHONIOENCODING=utf-8

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$LIB_DIR")"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/.env}"
GEN_FILE="${GEN_FILE:-$ROOT_DIR/.env.generated}"
DRY="${DRY:-}"
PROJECT_TAG_VALUE="smarthospital"

# ---------------------------------------------------------------- logging
say()  { printf '%s\n' "$*"; }
warn() { printf 'WARN: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 2; }

# ---------------------------------------------------------------- .env loading (never echoes values)
# Precedence: variables already in the process environment win over the file; inside the file the last line wins.
declare -A _FROM_FILE=()
load_env_file() {
  local f="$1" line k v
  [ -f "$f" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in ''|'#'*|[[:space:]]'#'*) continue ;; esac
    if [[ "$line" =~ ^[[:space:]]*(export[[:space:]]+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
      k="${BASH_REMATCH[2]}"; v="${BASH_REMATCH[3]}"
      v="${v%"${v##*[![:space:]]}"}"                                  # trim trailing blanks
      case "$v" in \"*\") v="${v#\"}"; v="${v%\"}" ;; \'*\') v="${v#\'}"; v="${v%\'}" ;; esac
      if [ -z "${!k+x}" ] || [ -n "${_FROM_FILE[$k]:-}" ]; then
        export "$k=$v"; _FROM_FILE[$k]=1
      fi
    fi
  done < "$f"
}

require_env() { # require_env NAME... : fail naming every missing variable (names only)
  local missing=() n
  for n in "$@"; do [ -n "${!n:-}" ] || missing+=("$n"); done
  if [ "${#missing[@]}" -gt 0 ]; then
    printf 'ERROR: missing required environment variable(s): %s\n       set them in .env (see .env.example) or inline.\n' "${missing[*]}" >&2
    exit 2
  fi
}

# ---------------------------------------------------------------- redaction + command wrappers
_SECRET_FLAGS=' --admin-password --password -p --value --account-key --connection-string --key --logs-workspace-key --client-secret --secret '
redact_cmd() { # prints the arguments as one line with secret-looking values replaced by ***
  local out="" prev="" prev2="" a orig mask_list=""
  for a in "$@"; do
    orig="$a"
    if [ -n "$mask_list" ] && [ "${a#--}" = "$a" ]; then a="***"
    else
      mask_list=""
      if [[ "$_SECRET_FLAGS" == *" $prev "* ]]; then a="***"
      elif [ "$prev2" = "webhook" ]; then a="***"                     # --action webhook NAME URI ...
      elif [ "$a" = "--webhook-receivers" ]; then mask_list=1
      elif [[ "$a" =~ ^(.*([Pp]assword|[Ss]ecret|[Kk]ey|[Tt]oken|[Ss]ig)=)(.+)$ ]]; then a="${BASH_REMATCH[1]}***"
      elif [[ "$a" =~ ^(postgres|postgresql)(\+[a-z0-9]+)?:// ]]; then a="***"
      elif [[ "$a" =~ ^https?://.*(hooks|webhook|\?).* ]]; then a="***"
      elif [[ "$a" == *"BEGIN "*"PRIVATE KEY"* ]]; then a="***"
      fi
    fi
    case "$a" in *[[:space:]\'\"\$]*) a="'${a//\'/\'\\\'\'}'" ;; esac
    out+="${out:+ }$a"; prev2="$prev"; prev="$orig"
  done
  printf '%s' "$out"
}
cmd_show() { printf '+ %s\n' "$(redact_cmd "$@")"; }

azx() { # state-changing az command: print it (redacted); run unless DRY
  cmd_show az "$@"
  [ -n "$DRY" ] && return 0
  az "$@" | tr -d '\r'
}
azx_retry() { # azx with retries (RBAC / identity replication delay): azx_retry TRIES SLEEP az-args...
  local tries="$1" nap="$2" i=1; shift 2
  cmd_show az "$@"
  [ -n "$DRY" ] && return 0
  while ! az "$@" | tr -d '\r'; do
    [ "$i" -ge "$tries" ] && return 1
    i=$((i + 1)); warn "retry $i/$tries in ${nap}s (replication delay?)"; sleep "$nap"
  done
}
azq() { # read-only az command; DRY: no call, prints it, returns 1 with empty output
  if [ -n "$DRY" ]; then printf '+ (read) %s\n' "$(redact_cmd az "$@")" >&2; return 1; fi
  az "$@" --only-show-errors 2>/dev/null | tr -d '\r'
}
azq_or() { # azq_or PLACEHOLDER az-args... : DRY prints the placeholder, real mode prints the value or fails
  local ph="$1"; shift
  if [ -n "$DRY" ]; then printf '+ (read) %s\n' "$(redact_cmd az "$@")" >&2; printf '%s' "$ph"; return 0; fi
  az "$@" --only-show-errors 2>/dev/null | tr -d '\r'
}
azexists() { # azexists az-args... (a "show" command); true when it returns an id
  local out; [ -n "$DRY" ] && { printf '+ (read) %s\n' "$(redact_cmd az "$@")" >&2; return 1; }
  out="$(az "$@" --only-show-errors --query id -o tsv 2>/dev/null | tr -d '\r')" || return 1
  [ -n "$out" ]
}
run_local() { cmd_show "$@"; [ -n "$DRY" ] && return 0; "$@"; }   # non-az state-changing command

# ---------------------------------------------------------------- tags
# Every resource we create gets these. teardown.sh selects on them. Reused resources are NEVER tagged.
build_tags() { TAGS=("project=$PROJECT_TAG_VALUE" "owner=$AZ_OWNER_TAG" "deployment=$AZ_SUFFIX"); }

# ---------------------------------------------------------------- naming
alnum() { printf '%s' "$1" | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9'; }
mkname() { # mkname ROLE MAXLEN dash|alnum : <role>-<prefix>-<suffix> or <prefix><role><suffix>, prefix shortened to fit
  local role="$1" max="$2" style="$3" p s n
  p="$(alnum "$AZ_PREFIX")"; s="$(alnum "$AZ_SUFFIX")"
  while :; do
    if [ "$style" = alnum ]; then n="${p}${role}${s}"; else n="${role}-${p}-${s}"; fi
    if [ "${#n}" -le "$max" ] || [ "${#p}" -le 1 ]; then break; fi
    p="${p%?}"
  done
  printf '%s' "$n"
}
derive_names() { # fills every AZ_*_NAME that the human did not set explicitly
  [[ "$AZ_PREFIX" =~ ^[a-z][a-z0-9]{1,9}$ ]] || die "AZ_PREFIX must be 2-10 chars, lowercase letters/digits, starting with a letter (got a different shape)"
  [[ "$AZ_SUFFIX" =~ ^[a-z0-9]{2,8}$ ]] || die "AZ_SUFFIX must be 2-8 chars, lowercase letters/digits"
  AZ_ACR_NAME="${AZ_ACR_NAME:-$(mkname acr 50 alnum)}"
  AZ_LAW_NAME="${AZ_LAW_NAME:-$(mkname law 63 dash)}"
  AZ_APPI_NAME="${AZ_APPI_NAME:-$(mkname appi 260 dash)}"
  AZ_CAE_NAME="${AZ_CAE_NAME:-$(mkname cae 32 dash)}"
  AZ_PG_NAME="${AZ_PG_NAME:-$(mkname pg 63 dash)}"
  AZ_SERVICEBUS_NAME="${AZ_SERVICEBUS_NAME:-$(mkname sb 50 dash)}"
  AZ_STORAGE_NAME="${AZ_STORAGE_NAME:-$(mkname st 24 alnum)}"
  AZ_KEYVAULT_NAME="${AZ_KEYVAULT_NAME:-$(mkname kv 24 dash)}"
  AZ_APIM_NAME="${AZ_APIM_NAME:-$(mkname apim 50 dash)}"
  AZ_AOAI_NAME="${AZ_AOAI_NAME:-$(mkname aoai 64 dash)}"
  AZ_SEARCH_NAME="${AZ_SEARCH_NAME:-$(mkname srch 60 dash)}"
  AZ_ACTION_GROUP_NAME="${AZ_ACTION_GROUP_NAME:-$(mkname ag 100 dash)}"
  AZ_BUDGET_NAME="${AZ_BUDGET_NAME:-$(mkname budget 60 dash)}"
  AZ_IDENTITY_PREFIX="${AZ_IDENTITY_PREFIX:-id-${AZ_PREFIX}-${AZ_SUFFIX}}"
  AZ_APP_PREFIX="${AZ_APP_PREFIX-${AZ_PREFIX}-}"            # shared resource group: avoid colliding with other people's app names
  AZ_PG_SKU="${AZ_PG_SKU:-Standard_B1ms}"; AZ_PG_VERSION="${AZ_PG_VERSION:-16}"; AZ_PG_STORAGE_GB="${AZ_PG_STORAGE_GB:-32}"
  PG_ADMIN_USER="${PG_ADMIN_USER:-pgadmin}"
  AZ_SEARCH_SKU="${AZ_SEARCH_SKU:-free}"
  AZ_LAW_DAILY_CAP_GB="${AZ_LAW_DAILY_CAP_GB:-1}"
  AZ_BUDGET_AMOUNT="${AZ_BUDGET_AMOUNT:-50}"
  AZ_AOAI_RG="${AZ_AOAI_RG:-$AZ_RESOURCE_GROUP}"
  AZ_STORAGE_CONTAINERS="${AZ_STORAGE_CONTAINERS:-${INVOICE_CONTAINER:-invoices}}"
  ALERT_EMAIL="${ALERT_EMAIL:-${AZ_ALERT_EMAIL:-}}"
  EVENT_MAX_DELIVERY="${EVENT_MAX_DELIVERY:-5}"
  export AZ_ACR_NAME AZ_LAW_NAME AZ_APPI_NAME AZ_CAE_NAME AZ_PG_NAME AZ_SERVICEBUS_NAME AZ_STORAGE_NAME AZ_KEYVAULT_NAME \
         AZ_APIM_NAME AZ_AOAI_NAME AZ_SEARCH_NAME AZ_ACTION_GROUP_NAME AZ_BUDGET_NAME AZ_IDENTITY_PREFIX AZ_APP_PREFIX \
         AZ_PG_SKU AZ_PG_VERSION AZ_PG_STORAGE_GB PG_ADMIN_USER AZ_SEARCH_SKU AZ_LAW_DAILY_CAP_GB AZ_BUDGET_AMOUNT \
         AZ_AOAI_RG AZ_STORAGE_CONTAINERS ALERT_EMAIL EVENT_MAX_DELIVERY
}

# ---------------------------------------------------------------- component and topology tables (context/01 sections 1 and 5)
SERVICES=(identity-service patient-service doctor-staff-service appointment-service emr-service lab-service pharmacy-service billing-service bed-ward-service notification-service)
AGENTS=(concierge-agent triage-agent clinical-docs-agent lab-results-agent pharmacy-safety-agent billing-insurance-agent operations-agent)
MCPS=(appointment-mcp patient-lite-mcp emr-read-mcp lab-mcp pharmacy-mcp billing-mcp operations-metrics-mcp)
COMPONENTS=("${SERVICES[@]}" orchestrator "${AGENTS[@]}" "${MCPS[@]}")      # 25 identities, +1 migrate
IDENTITY_NAMES=("${COMPONENTS[@]}" migrate)
DB_KEYS=(identity patient doctor_staff appointment emr lab pharmacy billing bed_ward notification orchestrator)   # db name = key, role = <key>_app
CLIENT_SECRET_COMPONENTS=("${SERVICES[@]}" orchestrator)                    # <component>-client-secret x11

# topic|subscription|consumer-component|event types (comma list, * = every type: filter 1=1)
SB_TABLE='patient-events|billing-service|billing-service|PatientRegistered
patient-events|emr-service|emr-service|PatientRegistered
patient-events|notification-service|notification-service|PatientRegistered
appointment-events|notification-service|notification-service|AppointmentBooked,AppointmentRescheduled,AppointmentCancelled
appointment-events|doctor-staff-service|doctor-staff-service|AppointmentBooked,AppointmentRescheduled,AppointmentCancelled,AppointmentNoShow
appointment-events|emr-service|emr-service|PatientCheckedIn
appointment-events|operations-agent|orchestrator|*
emr-events|lab-service|lab-service|LabOrdered
emr-events|pharmacy-service|pharmacy-service|PrescriptionIssued
emr-events|pharmacy-safety-agent|orchestrator|PrescriptionIssued
emr-events|billing-service|billing-service|EncounterClosed
emr-events|clinical-docs-agent|orchestrator|EncounterClosed
lab-events|emr-service|emr-service|LabResultReady
lab-events|billing-service|billing-service|LabResultReady
lab-events|notification-service|notification-service|LabResultReady,CriticalLabValueDetected,CriticalLabValueOverdue
lab-events|lab-results-agent|orchestrator|LabResultReady,CriticalLabValueDetected
pharmacy-events|billing-service|billing-service|MedicationDispensed
pharmacy-events|emr-service|emr-service|MedicationDispensed
pharmacy-events|notification-service|notification-service|StockBelowReorderLevel
pharmacy-events|operations-agent|orchestrator|StockBelowReorderLevel
bed-ward-events|billing-service|billing-service|PatientAdmitted,PatientDischarged,AdmissionCancelled
bed-ward-events|emr-service|emr-service|PatientAdmitted,PatientDischarged,AdmissionCancelled
bed-ward-events|notification-service|notification-service|PatientAdmitted,PatientDischarged
bed-ward-events|operations-agent|orchestrator|PatientAdmitted,PatientDischarged,AdmissionCancelled
billing-events|notification-service|notification-service|InvoiceGenerated,PaymentReceived
billing-events|billing-insurance-agent|orchestrator|InvoiceGenerated'
# topic|sender-component (Azure Service Bus Data Sender on the topic)
SB_SENDERS='patient-events|patient-service
appointment-events|appointment-service
emr-events|emr-service
lab-events|lab-service
pharmacy-events|pharmacy-service
bed-ward-events|bed-ward-service
billing-events|billing-service'

# ---------------------------------------------------------------- providers
# step -> resource provider that must be registered (registration needs subscription rights the human lacks)
declare -A STEP_PROVIDER=(
  [identities]=Microsoft.ManagedIdentity [keyvault]=Microsoft.KeyVault [log-analytics]=Microsoft.OperationalInsights
  [app-insights]=Microsoft.Insights [acr]=Microsoft.ContainerRegistry [container-apps-env]=Microsoft.App
  [postgres]=Microsoft.DBforPostgreSQL [service-bus]=Microsoft.ServiceBus [storage]=Microsoft.Storage
  [ai-search]=Microsoft.Search [aoai]=Microsoft.CognitiveServices [apim]=Microsoft.ApiManagement
  [role-assignments]=Microsoft.Authorization [budget]=Microsoft.Consumption [action-group]=Microsoft.Insights )
PROVIDERS_REQUIRED=(Microsoft.ServiceBus Microsoft.ApiManagement Microsoft.App Microsoft.DBforPostgreSQL Microsoft.Search Microsoft.KeyVault
  Microsoft.ContainerRegistry Microsoft.OperationalInsights Microsoft.Insights Microsoft.CognitiveServices Microsoft.Storage
  Microsoft.ManagedIdentity Microsoft.Authorization Microsoft.AlertsManagement Microsoft.Consumption)

provider_state() { # cached registrationState of one provider (DRY: assumed Registered)
  local p="$1" f="${TMPD:?}/prov_$1" s
  [ -n "$DRY" ] && { echo Registered; return 0; }
  if [ ! -f "$f" ]; then
    s="$(az provider show -n "$p" --query registrationState -o tsv --only-show-errors 2>/dev/null | tr -d '\r')" || s=""
    printf '%s' "${s:-Unknown}" > "$f"
  fi
  cat "$f"
}
provider_ok() { [ "$(provider_state "$1")" = "Registered" ]; }
provider_msg() { printf 'provider %s is not registered (state %s). Ask a subscription admin to run: az provider register -n %s   then re-run this script.' "$1" "$(provider_state "$1")" "$1"; }

# ---------------------------------------------------------------- secrets: generated straight into Key Vault, never printed
gen_secret() { printf 'Aa9%s' "$(openssl rand -hex "$(( ${1:-32} / 2 ))")"; }   # upper+lower+digit satisfies PostgreSQL complexity rules

secure_tmpdir() { # secure_tmpdir : sets TMPD (700) and an EXIT trap that removes it
  TMPD="$(mktemp -d)"; chmod 700 "$TMPD" 2>/dev/null || true
  trap 'rm -rf "$TMPD"' EXIT
}

# ---------------------------------------------------------------- .env / .env.generated writers (values never echoed)
upsert_file_var() { # upsert_file_var FILE KEY VALUE
  local f="$1" k="$2" v="$3" t
  [ -n "$DRY" ] && return 0
  [ -f "$f" ] || { : > "$f"; chmod 600 "$f" 2>/dev/null || true; }
  t="$(mktemp)"; { grep -v "^${k}=" "$f" || true; printf '%s=%s\n' "$k" "$v"; } > "$t"; cat "$t" > "$f"; rm -f "$t"
}
gen_set() { upsert_file_var "$GEN_FILE" "$1" "$2"; }

# ---------------------------------------------------------------- az session
az_login_check() {
  [ -n "$DRY" ] && return 0
  command -v az >/dev/null 2>&1 || die "Azure CLI (az) not found on PATH"
  az account show --only-show-errors -o none 2>/dev/null || die "not logged in: run  az login  first"
  if [ -n "${AZ_SUBSCRIPTION:-}" ]; then az account set --subscription "$AZ_SUBSCRIPTION" --only-show-errors; fi
}
sub_id() { azq_or "<subscription-id>" account show --query id -o tsv; }
