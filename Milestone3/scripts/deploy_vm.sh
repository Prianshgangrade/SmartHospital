#!/usr/bin/env bash
# Deploy Docker Hub images onto the target VM using SSH + docker compose (VM_HOST / VM_USER / VM_PASSWORD).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

TAG="${IMAGE_TAG:-latest}"
REMOTE_DIR="${VM_APP_DIR:-smarthospital-milestone3}"

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --tag=*) TAG="${arg#--tag=}" ;;
  esac
done

export DRY
load_env_file "$ENV_FILE"

if [ -n "$DRY" ]; then
  say "+ copy docker-compose.vm.yml to ${VM_USER:-vmuser}@${VM_HOST:-vmhost}:~/${REMOTE_DIR}"
  say "+ ssh ${VM_USER:-vmuser}@${VM_HOST:-vmhost}: docker login && docker compose -f docker-compose.vm.yml pull && run migrate && up -d"
  exit 0
fi

require_env VM_HOST VM_USER VM_PASSWORD DOCKERHUB_USERNAME DOCKERHUB_TOKEN

export SSHPASS="$VM_PASSWORD"
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null)

sshpass -e ssh "${SSH_OPTS[@]}" "$VM_USER@$VM_HOST" "mkdir -p ~/$REMOTE_DIR"
sshpass -e scp "${SSH_OPTS[@]}" "$ROOT_DIR/docker-compose.vm.yml" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/docker-compose.vm.yml"
if [ -f "$ROOT_DIR/.env.example" ]; then
  sshpass -e scp "${SSH_OPTS[@]}" "$ROOT_DIR/.env.example" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/.env.example"
fi

printf '%s\n' "$DOCKERHUB_TOKEN" | sshpass -e ssh "${SSH_OPTS[@]}" "$VM_USER@$VM_HOST" \
  "docker login -u '$DOCKERHUB_USERNAME' --password-stdin"

sshpass -e ssh "${SSH_OPTS[@]}" "$VM_USER@$VM_HOST" bash -s -- "$REMOTE_DIR" "$DOCKERHUB_USERNAME" "$TAG" <<'REMOTE_EOF'
set -euo pipefail
cd "$HOME/$1"
[ -f .env ] || cp .env.example .env
export DOCKERHUB_USERNAME="$2"
export IMAGE_TAG="$3"
docker compose -f docker-compose.vm.yml pull
docker compose -f docker-compose.vm.yml run --rm migrate
docker compose -f docker-compose.vm.yml up -d --remove-orphans
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8101/health >/dev/null && curl -fsS http://127.0.0.1:8300/health >/dev/null; then
    echo "VM health checks passed (identity :8101, orchestrator :8300)"
    exit 0
  fi
  sleep 2
done
echo "ERROR: VM health checks timed out" >&2
exit 1
REMOTE_EOF
