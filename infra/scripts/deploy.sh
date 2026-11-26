#!/usr/bin/env bash
# Deploy a pipeline image tag on the VPS (called by .github/workflows/deploy-pipeline.yml
# over SSH, or by hand). Records the tag in /srv/gta6fx/.env, pulls it, keeps db + caddy
# up, and applies migrations. Rolling back = running this with an older tag.
#
# Usage: infra/scripts/deploy.sh <image-tag>     e.g. deploy.sh 3f2a1c9 (a git SHA)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${GTA6FX_ENV_FILE:-/srv/gta6fx/.env}"
TAG="${1:?usage: deploy.sh <image-tag>}"

if [[ ! "$TAG" =~ ^[A-Za-z0-9_.-]{1,128}$ ]]; then
  echo "refusing odd image tag: $TAG" >&2
  exit 2
fi
[[ -f "$ENV_FILE" ]] || { echo "missing $ENV_FILE (run bootstrap.sh first)" >&2; exit 1; }

# Rewrite in place without `sed -i` (GNU/BSD differ); `cat >` keeps the file's mode 600.
tmp="$(mktemp)"
grep -v '^PIPELINE_TAG=' "$ENV_FILE" >"$tmp" || true
echo "PIPELINE_TAG=$TAG" >>"$tmp"
cat "$tmp" >"$ENV_FILE"
rm -f "$tmp"

# GTA6FX_SKIP_PULL=1 only for local stack tests with an image built on the machine.
if [[ "${GTA6FX_SKIP_PULL:-0}" != "1" ]]; then
  "$HERE/compose.sh" --profile jobs pull pipeline
fi
"$HERE/compose.sh" up -d --wait db caddy
"$HERE/compose.sh" run --rm pipeline db upgrade
"$HERE/compose.sh" run --rm pipeline db current
echo "deployed pipeline tag $TAG"
