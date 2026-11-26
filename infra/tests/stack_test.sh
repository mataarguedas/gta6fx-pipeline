#!/usr/bin/env bash
# Local end-to-end test of the production stack and the VPS scripts (deploy.sh, nightly.sh,
# backup.sh) against a locally built image, in a throwaway directory and compose project.
#
# Usage: infra/tests/stack_test.sh [image]   (default gta6fx-pipeline:local; needs Docker)
# Build first: docker build -f infra/Dockerfile.pipeline -t gta6fx-pipeline:local .
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${1:-gta6fx-pipeline:local}"
BASE="$(mktemp -d)"
PORT="${STACK_TEST_PORT:-18081}"

export GTA6FX_BASE="$BASE"
export GTA6FX_APP_DIR="$ROOT"
export GTA6FX_ENV_FILE="$BASE/.env"
export COMPOSE_PROJECT_NAME="gta6fx-stacktest-$$"
export GTA6FX_HTTP_PORT="$PORT" GTA6FX_HTTPS_PORT="$((PORT + 1))"
export GTA6FX_SKIP_PULL=1

cleanup() {
  "$ROOT/infra/scripts/compose.sh" --profile jobs down -v --remove-orphans >/dev/null 2>&1 || true
  # Files written by the container user (uid 10001) need a container to remove them.
  docker run --rm -v "$BASE:/b" alpine:3.20 sh -c 'rm -rf /b/* /b/.[!.]*' >/dev/null 2>&1 || true
  rm -rf "$BASE"
}
trap cleanup EXIT

mkdir -p "$BASE/publish/v1" "$BASE/raw" "$BASE/backups"
chmod -R 777 "$BASE/publish" "$BASE/raw"
sed -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=stacktest-$(openssl rand -hex 8)|" \
  -e "s|^PIPELINE_IMAGE=.*|PIPELINE_IMAGE=${IMAGE%:*}|" \
  -e "s|^DATA_DOMAIN=.*|DATA_DOMAIN=:80|" \
  -e "s|^OPENAI_API_KEY=.*|OPENAI_API_KEY=|" \
  -e "s|^REVALIDATE_URL=.*|REVALIDATE_URL=|" \
  "$ROOT/infra/prod.env.example" >"$GTA6FX_ENV_FILE"
chmod 600 "$GTA6FX_ENV_FILE"

echo "--- deploy.sh ${IMAGE##*:}"
"$ROOT/infra/scripts/deploy.sh" "${IMAGE##*:}"
grep -q "^PIPELINE_TAG=${IMAGE##*:}$" "$GTA6FX_ENV_FILE"

echo "--- nightly.sh (dry run, empty database)"
"$ROOT/infra/scripts/nightly.sh" --dry-run --skip-ingest --no-ai --today 2026-12-22

echo "--- second night, then rollback.sh to the first run"
first="$(basename "$(readlink "$BASE/publish/v1/latest")")"
"$ROOT/infra/scripts/nightly.sh" --dry-run --skip-ingest --no-ai --today 2026-12-23 >/dev/null
second="$(basename "$(readlink "$BASE/publish/v1/latest")")"
[[ "$first" != "$second" ]] || { echo "second run did not move latest"; exit 1; }
"$ROOT/infra/scripts/rollback.sh" "$first"
[[ "$(basename "$(readlink "$BASE/publish/v1/latest")")" == "$first" ]] || { echo "rollback failed"; exit 1; }
if "$ROOT/infra/scripts/rollback.sh" "../../etc" 2>/dev/null; then echo "rollback accepted a bad id"; exit 1; fi

echo "--- caddy serves latest"
code="$(curl -sS -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/v1/latest/bundle.json")"
[[ "$code" == "200" ]] || { echo "bundle.json: HTTP $code"; exit 1; }
curl -sS "http://127.0.0.1:${PORT}/v1/latest/bundle.json" | python3 -c \
  'import json,sys; b=json.load(sys.stdin); assert b["status"]=="collecting", b["status"]; print("bundle status", b["status"])'

echo "--- backup.sh twice with KEEP=1 (prune)"
GTA6FX_BACKUP_KEEP=1 "$ROOT/infra/scripts/backup.sh"
sleep 1
GTA6FX_BACKUP_KEEP=1 "$ROOT/infra/scripts/backup.sh"
n="$(find "$BASE/backups" -name 'gta6fx-*.dump' | wc -l | tr -d ' ')"
[[ "$n" == "1" ]] || { echo "expected 1 backup after prune, found $n"; exit 1; }

echo "--- database is not reachable from the host"
if docker port "$("$ROOT/infra/scripts/compose.sh" ps -q db)" 5432 >/dev/null 2>&1; then
  echo "db port 5432 is published"; exit 1
fi

echo "stack test passed"
