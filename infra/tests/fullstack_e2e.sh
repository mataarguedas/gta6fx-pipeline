#!/usr/bin/env bash
# Full-stack e2e (Prompt 20, CI job "fullstack"): pipeline image -> Postgres -> nightly dry
# run -> Caddy serving the publish tree -> Playwright with DATA_SOURCE=remote against it.
#
# Usage: infra/tests/fullstack_e2e.sh [image]   (default gta6fx-pipeline:local)
# Needs Docker, pnpm, and Playwright's Chromium (pnpm -C apps/web exec playwright install).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="${1:-gta6fx-pipeline:local}"
PORT="${FULLSTACK_PORT:-18090}"
NET="gta6fx-fullstack-$$"
DB="gta6fx-fullstack-db-$$"
CADDY="gta6fx-fullstack-caddy-$$"
TREE="$(mktemp -d)"
PASS="fullstack-$(openssl rand -hex 8)"

cleanup() {
  docker rm -f "$DB" "$CADDY" >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker run --rm -v "$TREE:/t" alpine:3.20 sh -c 'rm -rf /t/* /t/.[!.]*' >/dev/null 2>&1 || true
  rm -rf "$TREE"
}
trap cleanup EXIT

docker network create "$NET" >/dev/null
docker run -d --name "$DB" --network "$NET" -e POSTGRES_USER=gta6fx -e POSTGRES_PASSWORD="$PASS" \
  -e POSTGRES_DB=gta6fx postgres:16-alpine >/dev/null
for _ in $(seq 1 60); do
  docker exec "$DB" pg_isready -U gta6fx -d gta6fx >/dev/null 2>&1 && break
  sleep 1
done
sleep 2

URL="postgresql+psycopg://gta6fx:${PASS}@${DB}:5432/gta6fx"
chmod 777 "$TREE"
echo "--- migrate"
docker run --rm --network "$NET" -e DATABASE_URL="$URL" "$IMAGE" db upgrade
echo "--- nightly dry run (empty database)"
docker run --rm --network "$NET" -e DATABASE_URL="$URL" -e GIT_SHA=fullstack \
  -v "$TREE:/srv/publish" "$IMAGE" run nightly --dry-run --skip-ingest --no-ai --today 2026-12-22

echo "--- caddy"
docker run -d --name "$CADDY" -p "127.0.0.1:${PORT}:80" -e DATA_DOMAIN=":80" \
  -e CORS_ORIGIN_REGEX='^http://127\.0\.0\.1:[0-9]+$' \
  -v "$ROOT/infra/Caddyfile:/etc/caddy/Caddyfile:ro" -v "$TREE:/srv/publish:ro" \
  caddy:2.10-alpine >/dev/null
for _ in $(seq 1 30); do
  curl -fsS -o /dev/null "http://127.0.0.1:${PORT}/v1/latest/bundle.json" 2>/dev/null && break
  sleep 0.5
done

echo "--- playwright (DATA_SOURCE=remote)"
cd "$ROOT/apps/web"
E2E_REMOTE=1 DATA_BASE_URL="http://127.0.0.1:${PORT}/v1/latest" pnpm exec playwright test
