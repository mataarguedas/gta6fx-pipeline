#!/usr/bin/env bash
# Validates infra/docker-compose.prod.yml against the env template (no real secrets needed)
# and asserts the safety properties Prompt 20 asks for.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT/infra"

export GTA6FX_ENV_FILE=prod.env.example
export POSTGRES_PASSWORD=ci-placeholder-not-a-secret

docker compose -f docker-compose.prod.yml --env-file prod.env.example config -q
cfg="$(docker compose -f docker-compose.prod.yml --env-file prod.env.example --profile jobs config --format json)"

fail=0
expect() {
  local desc="$1" got="$2" want="$3"
  if [[ "$got" == "$want" ]]; then echo "ok   - $desc"; else echo "FAIL - $desc: got '$got', want '$want'"; fail=1; fi
}
q() { python3 -c "import json,sys; c=json.load(sys.stdin); print($1)" <<<"$cfg"; }

expect "db publishes no ports" "$(q 'len(c["services"]["db"].get("ports", []))')" "0"
expect "db is only on the internal network" "$(q 'sorted(c["services"]["db"]["networks"])')" "['internal']"
expect "internal network has no outside route" "$(q 'c["networks"]["internal"].get("internal", False)')" "True"
expect "pipeline is a one-shot job" "$(q 'c["services"]["pipeline"].get("profiles")')" "['jobs']"
expect "pipeline never restarts" "$(q 'c["services"]["pipeline"].get("restart")')" "no"
expect "only caddy publishes ports" \
  "$(q 'sorted(n for n,s in c["services"].items() if s.get("ports"))')" "['caddy']"
expect "caddy mounts the publish tree read-only" \
  "$(q 'next(v.get("read_only", False) for v in c["services"]["caddy"]["volumes"] if v["target"]=="/srv/publish")')" "True"
expect "db has a healthcheck" "$(q '"healthcheck" in c["services"]["db"]')" "True"

# Missing required variables must fail loudly, not start with empty secrets.
if env -u POSTGRES_PASSWORD GTA6FX_ENV_FILE=prod.env.example \
  docker compose -f docker-compose.prod.yml --env-file prod.env.example config -q 2>/dev/null; then
  echo "FAIL - compose accepted an empty POSTGRES_PASSWORD"; fail=1
else
  echo "ok   - empty POSTGRES_PASSWORD is rejected"
fi

exit "$fail"
