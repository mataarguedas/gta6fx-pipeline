# Runbook

Day-2 operations on the VPS. Setup is in [deploy.md](deploy.md). All commands run as `deploy`
on the server (`ssh deploy@SERVER`) unless marked otherwise. `C` below is short for:

```bash
C=/srv/gta6fx/app/infra/scripts/compose.sh
```

## Health at a glance

```bash
systemctl list-timers 'gta6fx-*'
```

```bash
journalctl -u gta6fx-nightly --since today --no-pager | tail -n 50
```

```bash
$C ps
```

```bash
curl -s https://DATA_DOMAIN/v1/latest/manifest.json | head -c 600
```

`manifest.json` has the run id, git SHA, `data_through`, and per-source freshness (stale
cities, Trends rate limits, errors). Every run is also a row in `model_runs` (status, error).
If `HEALTHCHECK_URL` is set, a missed or failed run alerts there.

## Rerun a failed night

A failed run never moves `latest` (the site keeps serving the last good bundle). Find the
error, fix it, and rerun:

```bash
journalctl -u gta6fx-nightly -n 200 --no-pager
```

```bash
sudo systemctl start gta6fx-nightly.service
```

Variants (run the script directly to pass flags):

```bash
/srv/gta6fx/app/infra/scripts/nightly.sh --skip-ingest
```

```bash
/srv/gta6fx/app/infra/scripts/nightly.sh --no-ai
```

```bash
/srv/gta6fx/app/infra/scripts/nightly.sh --game GTA6
```

`--skip-ingest` reuses the data already in Postgres (e.g. a portal was down); `--no-ai` uses
template summaries (OpenAI errors or budget). A single city failing does not fail the run;
more than 30% of cities failing does.

## Roll `latest` back to a previous run

The last 7 runs are kept under `publish/v1/runs/`. `rollback.sh` swaps the `latest` link
atomically (inside a pipeline container, since the files belong to the container user) and
then calls the revalidate webhook if it is configured:

```bash
ls /srv/gta6fx/publish/v1/runs/
```

```bash
/srv/gta6fx/app/infra/scripts/rollback.sh 2026-12-21T09:00:00Z-ab12cd
```

The next nightly run publishes a new run and moves `latest` forward again. To hold the
rollback, pause the timer first: `sudo systemctl stop gta6fx-nightly.timer` (and `start` it later).

## Roll back the pipeline image

Images are tagged by git SHA. Redeploy an earlier one (migrations only move forward; if the
bad release added a migration, downgrade first with `$C run --rm pipeline db downgrade -1`):

```bash
/srv/gta6fx/app/infra/scripts/deploy.sh <older-sha>
```

## Rotate secrets

Never paste secrets into chat, issues, or commit messages. Edit `/srv/gta6fx/.env` in place
(mode 600). A container picks up new values on its next start: the pipeline on the next run,
Caddy after `$C up -d caddy`.

| Secret | Steps |
|--------|-------|
| `REVALIDATE_SECRET` | `openssl rand -hex 32`; set it in `.env` **and** in Vercel (Production env), then redeploy the Vercel project. Until both match, revalidation returns 401 and the site refreshes on its 6-hour timer. |
| `POSTGRES_PASSWORD` | `NEW=$(openssl rand -hex 32)`; `$C exec -T db psql -U gta6fx -d gta6fx -c "ALTER USER gta6fx PASSWORD '$NEW'"`; put `$NEW` in `.env`; `unset NEW`. |
| `OPENAI_API_KEY` | Create a new key (with the dashboard usage limit), put it in `.env`, revoke the old key. |
| `SOCRATA_APP_TOKEN`, `FBI_API_KEY` | Issue a new token or key, update `.env`, revoke the old one. |
| CI deploy key | New `ssh-keygen -t ed25519`; add the public key to `~deploy/.ssh/authorized_keys`, update `DEPLOY_SSH_KEY` in GitHub, then delete the old line from `authorized_keys`. |
| Server host key changed | Update `DEPLOY_KNOWN_HOSTS` from `ssh-keyscan -t ed25519 SERVER` (verify the fingerprint out of band first). |

## Add or remove a city

On your machine (needs network; see CLAUDE.md §3):

1. Edit `pipeline/src/gta6fx/config/cities.yaml` (adapter, dataset ref, fields, offense map).
2. `uv run gta6fx cities verify --city <slug>`: check it against the PRD §4.3 rules.
3. `uv run gta6fx cities verify`: regenerates `cities.verified.yaml` and
   `docs/city-verification.md`. Commit both with a recorded HTTP fixture and tests.
4. Merge to `main`: CI builds and deploys the new image.

Then on the server, backfill the new city's history (removal needs no step: excluded cities
are no longer analyzed or published, and their old daily counts stay in Postgres unused):

```bash
$C run --rm pipeline ingest cities --city <slug> --backfill
```

## Restore Postgres from a backup

Backups: `/srv/gta6fx/backups/gta6fx-<UTC timestamp>.dump`, daily at 08:30 UTC, 7 kept,
each checked with `pg_restore --list` when written.

```bash
sudo systemctl stop gta6fx-nightly.timer gta6fx-backup.timer
ls -1 /srv/gta6fx/backups/
DUMP=/srv/gta6fx/backups/gta6fx-2026-12-21T083000Z.dump
$C up -d --wait db
$C exec -T db pg_restore --clean --if-exists --no-owner -U gta6fx -d gta6fx < "$DUMP"
$C run --rm pipeline db current
/srv/gta6fx/app/infra/scripts/nightly.sh --skip-ingest
sudo systemctl start gta6fx-nightly.timer gta6fx-backup.timer
```

Copy a backup off the server (from your machine):

```bash
scp deploy@SERVER:/srv/gta6fx/backups/gta6fx-2026-12-21T083000Z.dump .
```

### If every backup is lost

The raw Parquet archive (`/srv/gta6fx/raw/<city>/<yyyy>/<mm>.parquet`) holds every pulled
incident month. **Today there is no offline replay command**: aggregation reads the archive
during an ingest pull. Recovery is therefore a re-ingest (`$C run --rm pipeline db upgrade`,
then `ingest cities --backfill` and `ingest national --force`), which re-downloads from the
portals; Trends needs `ingest trends --force` or the manual CSV import
(docs/trends-manual-import.md) for windows Google no longer serves. A `gta6fx ingest replay`
command that rebuilds `daily_counts` from the archive alone would remove the dependency on
the portals; it is a known gap.

## Disk and memory

```bash
df -h /srv /var/lib/docker
```

```bash
docker system df
```

```bash
docker image prune -af --filter "until=168h"
```

Logs are capped by `/etc/docker/daemon.json` (10 MB × 3 per container). Old image tags are
the main growth; the prune above removes images unused for a week.
