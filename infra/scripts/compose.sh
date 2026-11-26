#!/usr/bin/env bash
# `docker compose` with the production file and env, from anywhere on the VPS.
# Usage: infra/scripts/compose.sh <compose args...>   e.g. compose.sh ps
set -euo pipefail
APP_DIR="${GTA6FX_APP_DIR:-/srv/gta6fx/app}"
ENV_FILE="${GTA6FX_ENV_FILE:-/srv/gta6fx/.env}"
export GTA6FX_ENV_FILE="$ENV_FILE"
exec docker compose -f "$APP_DIR/infra/docker-compose.prod.yml" --env-file "$ENV_FILE" "$@"
