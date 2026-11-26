#!/usr/bin/env bash
# Point `latest` at an earlier published run (docs/runbook.md), atomically, then ask the site
# to refresh. Runs the swap inside a pipeline container because the publish tree belongs to
# the container user (uid 10001).
#
# Usage: infra/scripts/rollback.sh <run_id>     (list runs: ls /srv/gta6fx/publish/v1/runs)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${GTA6FX_ENV_FILE:-/srv/gta6fx/.env}"
RUN="${1:?usage: rollback.sh <run_id>}"

if [[ ! "$RUN" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z-[A-Za-z0-9]+$ ]]; then
  echo "not a run id: $RUN" >&2
  exit 2
fi

"$HERE/compose.sh" run --rm --no-deps --entrypoint sh pipeline -c \
  "cd /srv/publish/v1 && test -d 'runs/$RUN' && ln -sfn 'runs/$RUN' .latest.tmp && mv -T .latest.tmp latest && echo \"latest -> \$(readlink latest)\""

url="$(grep -E '^REVALIDATE_URL=' "$ENV_FILE" | cut -d= -f2- || true)"
secret="$(grep -E '^REVALIDATE_SECRET=' "$ENV_FILE" | cut -d= -f2- || true)"
if [[ -n "$url" && -n "$secret" ]]; then
  if curl -fsS -o /dev/null -X POST -H "x-revalidate-secret: $secret" "$url"; then
    echo "site revalidated"
  else
    echo "warning: revalidate failed; the site refreshes on its 6-hour timer" >&2
  fi
else
  echo "REVALIDATE_URL/SECRET not set: the site refreshes on its 6-hour timer"
fi
