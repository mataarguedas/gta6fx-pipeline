#!/usr/bin/env bash
# Nightly run (systemd gta6fx-nightly.service): make sure db and caddy are up, then run the
# one-shot pipeline container. Extra arguments go to `gta6fx run nightly`
# (e.g. nightly.sh --skip-ingest). A failed run exits non-zero and leaves `latest` alone.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
"$HERE/compose.sh" up -d --wait db caddy
exec "$HERE/compose.sh" run --rm pipeline run nightly "$@"
