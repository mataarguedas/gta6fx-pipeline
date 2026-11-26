#!/usr/bin/env bash
# Caddy config test (Prompt 20): serves a tiny publish tree with infra/Caddyfile over plain
# HTTP and checks CORS, cache headers, and that only /v1/latest and /v1/runs are public.
#
# Usage: infra/tests/caddy_test.sh [caddy image]   (needs Docker and curl)
set -euo pipefail

IMAGE="${1:-caddy:2.10-alpine}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PORT="${CADDY_TEST_PORT:-18080}"
NAME="gta6fx-caddy-test-$$"
ALLOWED="https://gta6fx.vercel.app"
TREE="$(mktemp -d)"
FAILURES=0

cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  rm -rf "$TREE"
}
trap cleanup EXIT

mkdir -p "$TREE/v1/runs/run-1"
printf '{"ok":true}\n' >"$TREE/v1/runs/run-1/bundle.json"
ln -s runs/run-1 "$TREE/v1/latest"
printf 'secret\n' >"$TREE/v1/.env"
chmod -R a+rX "$TREE"

docker run -d --name "$NAME" -p "127.0.0.1:${PORT}:8080" \
  -e DATA_DOMAIN=":8080" \
  -e CORS_ORIGIN_REGEX='^https://(gta6fx\.vercel\.app|gta6fx-[a-z0-9-]+-example\.vercel\.app)$' \
  -v "$ROOT/infra/Caddyfile:/etc/caddy/Caddyfile:ro" \
  -v "$TREE:/srv/publish:ro" \
  "$IMAGE" >/dev/null

BASE="http://127.0.0.1:${PORT}"
for _ in $(seq 1 30); do
  curl -fsS -o /dev/null "$BASE/v1/latest/bundle.json" 2>/dev/null && break
  sleep 0.5
done

# header NAME from a response dump (case-insensitive), trimmed
header() { grep -i "^$1:" | head -n1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//'; }

check() {
  local desc="$1" got="$2" want="$3"
  if [[ "$got" == "$want" ]]; then
    echo "ok   - $desc"
  else
    echo "FAIL - $desc: got '$got', want '$want'"
    FAILURES=$((FAILURES + 1))
  fi
}

resp="$(curl -sS -D - -o /dev/null -H "Origin: $ALLOWED" "$BASE/v1/latest/bundle.json")"
check "latest is served" "$(head -n1 <<<"$resp" | awk '{print $2}')" "200"
check "latest has max-age=300" "$(header Cache-Control <<<"$resp")" "public, max-age=300"
check "allowed origin is echoed" "$(header Access-Control-Allow-Origin <<<"$resp")" "$ALLOWED"
check "JSON content type" "$(header Content-Type <<<"$resp")" "application/json; charset=utf-8"

resp="$(curl -sS -D - -o /dev/null -H "Origin: https://gta6fx-git-feature-example.vercel.app" "$BASE/v1/latest/bundle.json")"
check "preview deployment origin is allowed" "$(header Access-Control-Allow-Origin <<<"$resp")" \
  "https://gta6fx-git-feature-example.vercel.app"

resp="$(curl -sS -D - -o /dev/null -H "Origin: https://evil.example" "$BASE/v1/latest/bundle.json")"
check "unknown origin gets no CORS header" "$(header Access-Control-Allow-Origin <<<"$resp")" ""

resp="$(curl -sS -D - -o /dev/null -H "Origin: https://gta6fx.vercel.app.evil.example" "$BASE/v1/latest/bundle.json")"
check "lookalike origin gets no CORS header" "$(header Access-Control-Allow-Origin <<<"$resp")" ""

code="$(curl -sS -o /dev/null -w '%{http_code}' -X OPTIONS -H "Origin: https://evil.example" \
  -H "Access-Control-Request-Method: GET" "$BASE/v1/latest/bundle.json")"
check "unknown-origin preflight is rejected" "$code" "403"

code="$(curl -sS -o /dev/null -w '%{http_code}' -X OPTIONS -H "Origin: $ALLOWED" \
  -H "Access-Control-Request-Method: GET" "$BASE/v1/latest/bundle.json")"
check "allowed preflight succeeds" "$code" "204"

resp="$(curl -sS -D - -o /dev/null "$BASE/v1/runs/run-1/bundle.json")"
check "runs are immutable" "$(header Cache-Control <<<"$resp")" "public, max-age=31536000, immutable"

check "dotfiles are not served" "$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/v1/.env")" "404"
check "paths outside /v1/latest and /v1/runs are 404" \
  "$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/v1/")" "404"
check "root is 404" "$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/")" "404"

resp="$(curl -sS -D - -o /dev/null -H 'Accept-Encoding: gzip' "$BASE/v1/latest/bundle.json")"
check "no Server header" "$(header Server <<<"$resp")" ""

if ((FAILURES > 0)); then
  echo "$FAILURES check(s) failed"
  docker logs "$NAME" 2>&1 | tail -n 20
  exit 1
fi
echo "all Caddy checks passed"
