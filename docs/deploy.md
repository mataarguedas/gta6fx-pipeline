# Deploy

How GTA 6 Effect Tracker runs in production (PRD §8), and how to set it up from nothing.
Day-2 operations are in [runbook.md](runbook.md); costs in [budget.md](budget.md).

```
VPS (Docker Compose, infra/docker-compose.prod.yml)
  systemd timers ──► nightly.sh ──► pipeline container (one-shot) ──► Postgres (internal only)
                                         │ writes /srv/gta6fx/publish/v1/{runs/<id>, latest}
                                         ▼
                                       Caddy ──► https://<DATA_DOMAIN>/v1/latest/*.json
                                                             │ server-side fetch + revalidate webhook
                                                             ▼
                                                  Vercel (apps/web, Hobby) ──► visitors
GitHub Actions: CI on every PR/push; on main, deploy-pipeline.yml builds the image → GHCR → SSH deploy.
```

## What's in `infra/`

| File | Purpose |
|------|---------|
| `Dockerfile.pipeline` | `python:3.12-slim` + uv, locked deps only, non-root user (uid 10001), entrypoint `gta6fx` |
| `docker-compose.prod.yml` | `db` (Postgres 16, internal network, tuned for 2–4 GB), `pipeline` (one-shot, profile `jobs`), `caddy` (only published service) |
| `Caddyfile` | Serves `/v1/latest/*` (max-age=300) and `/v1/runs/*` (immutable); CORS only for allowed origins; everything else 404 |
| `prod.env.example` | Template for `/srv/gta6fx/.env` |
| `systemd/` | `gta6fx-nightly.{service,timer}` (09:00 UTC, `Persistent=true`), `gta6fx-backup.{service,timer}` (08:30 UTC) |
| `scripts/bootstrap.sh` | Idempotent server setup (user, SSH, ufw, unattended-upgrades, Docker, dirs, `.env`, timers) |
| `scripts/deploy.sh <tag>` | Record the image tag, pull, keep db + caddy up, migrate |
| `scripts/nightly.sh` | What the timer runs: `up db caddy`, then `run --rm pipeline run nightly` |
| `scripts/backup.sh` | `pg_dump -Fc`, verified with `pg_restore --list`, keeps 7 |
| `scripts/compose.sh` | `docker compose` with the prod file and env, for manual commands |
| `tests/` | CI checks: compose properties, Caddy behavior, full stack, full-stack e2e |

## 1. Server

Any small x86-64 or Arm64 VPS with Ubuntu 24.04 or Debian 12, **2 GB RAM minimum (4 GB
recommended)**, and a public IP. The PRD names Hetzner; see [budget.md](budget.md) before
ordering, because the price check on 2026-11-26 did not confirm ≤ $5/month.

### On Hetzner Cloud (a new project in an existing account)

Projects only group resources; billing stays on the same account. In the
[Hetzner Console](https://console.hetzner.com/):

1. **New project:** Projects → **+ New project** → name it `gta6fx` → open it.
2. **SSH key:** Security → SSH keys → **Add SSH key** → paste your public key
   (`cat ~/.ssh/id_ed25519.pub`). Keys are per project, so add it again even if another
   project has it.
3. **Firewall:** Firewalls → **Create firewall** `gta6fx-web`. Inbound rules: TCP 22, TCP 80,
   TCP 443, UDP 443 (any IPv4/IPv6). Leave outbound open. This complements ufw on the server.
4. **Server:** Servers → **Add server**:
   - **Location:** Nuremberg, Falkenstein, or Helsinki offer the cheapest shared plans; Ashburn
     or Hillsboro (US) offer CPX plans only. If a plan shows as unavailable, try another location.
   - **Image:** Ubuntu 24.04.
   - **Type:** shared vCPU, 2 vCPU / 4 GB: **CX23** (x86) or **CAX11** (Arm). On Arm, set the
     GitHub variable `PIPELINE_PLATFORMS=linux/arm64`. 2 GB (e.g. CPX11) also works but is tight.
   - **Networking:** keep public IPv4 and IPv6 (GitHub Actions and Let's Encrypt need IPv4).
   - **SSH keys:** select the key from step 2. **Firewalls:** select `gta6fx-web`.
   - **Backups:** off (the server's own `pg_dump` timer covers the database; Hetzner backups
     add 20% to the price). **Name:** `gta6fx`.
   - Check the monthly price shown before **Create & Buy now**, and record it in
     [budget.md](budget.md).
5. Copy the server's IPv4 (and IPv6) address from its overview page for DNS (step 3) and the
   GitHub `DEPLOY_HOST` secret.

Then continue below from your machine.

### Any provider

Create it with your SSH public key installed for root, then from your machine:

```bash
scp -r infra root@SERVER:/root/gta6fx-infra
```

```bash
scp ~/.ssh/id_ed25519.pub root@SERVER:/root/deploy_key.pub
```

```bash
ssh root@SERVER "bash /root/gta6fx-infra/scripts/bootstrap.sh --pubkey /root/deploy_key.pub"
```

Bootstrap is safe to re-run. It never prints secrets; it generates `POSTGRES_PASSWORD` and
`REVALIDATE_SECRET` into `/srv/gta6fx/.env` (mode 600) if they are empty. Root keeps key-only
SSH access (`PermitRootLogin prohibit-password`); everything else runs as `deploy`.

## 2. Environment

Edit `/srv/gta6fx/.env` on the server (`ssh deploy@SERVER`, then `nano /srv/gta6fx/.env`):

| Key | Value |
|-----|-------|
| `DATA_DOMAIN` | e.g. `data.example.com` (a subdomain of a domain you already own, PRD §10) |
| `CORS_ORIGIN_REGEX` | your Vercel production domain and this project's preview URLs |
| `PIPELINE_IMAGE` | `ghcr.io/<github-user>/gta6fx-pipeline` (lowercase) |
| `REVALIDATE_URL` | `https://<your-site>/api/revalidate` |
| `REVALIDATE_SECRET` | generated; copy the same value into Vercel (step 5) |
| `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_MONTHLY_BUDGET_USD` | summaries; leave the key empty to use templates only |
| `SOCRATA_APP_TOKEN`, `FBI_API_KEY` | data sources |
| `HEALTHCHECK_URL` | optional Healthchecks.io ping URL |
| `REPO_URL` | the public repo URL (sent in the HTTP `User-Agent`) |

To read a value without printing the others: `grep '^REVALIDATE_SECRET=' /srv/gta6fx/.env`.

## 3. DNS

Point an `A` (and `AAAA` if the server has IPv6) record for `DATA_DOMAIN` at the server.
Caddy obtains the TLS certificate automatically on first start (ports 80 and 443 must be open;
bootstrap opens them).

## 4. GitHub: image builds and deploys

1. **GHCR visibility.** After the first image push, open the package `gta6fx-pipeline` on GitHub
   and set it to **public** (free for public repos, and the server pulls without credentials).
   If you keep it private, run `docker login ghcr.io` on the server as `deploy` with a token
   that has `read:packages` only.
2. **Deploy key.** Generate a key just for CI: `ssh-keygen -t ed25519 -f gta6fx_deploy -N ""`.
   Add `gta6fx_deploy.pub` to `/home/deploy/.ssh/authorized_keys` on the server.
3. **Environment `production`** (Settings → Environments) with secrets:
   - `DEPLOY_HOST`: server IP or hostname
   - `DEPLOY_USER`: `deploy`
   - `DEPLOY_SSH_KEY`: contents of `gta6fx_deploy` (private key)
   - `DEPLOY_KNOWN_HOSTS`: output of `ssh-keyscan -t ed25519 SERVER` (pins the host key; the
     workflow refuses unknown hosts)
4. **Repository variables**: `DEPLOY_ENABLED=true`; optional `PIPELINE_PLATFORMS`
   (`linux/amd64` default, `linux/arm64` for Ampere servers, or both comma-separated).

Every push to `main` that passes CI and touches `pipeline/`, `contracts/`, `infra/`, or the
lockfile builds `ghcr.io/<user>/gta6fx-pipeline:<sha>` (+ `latest`), syncs `infra/` to the
server, and runs `deploy.sh <sha>` (pull + migrate). Run it by hand from the Actions tab
(**Deploy pipeline → Run workflow**) for the first deploy. Changes to `infra/systemd/` or to
bootstrap itself need a re-run of bootstrap on the server (`sudo bash
/srv/gta6fx/app/infra/scripts/bootstrap.sh`).

## 5. Vercel (Hobby)

1. Import the GitHub repo; **Root Directory** `apps/web`; framework Next.js; install command
   `pnpm install --frozen-lockfile`.
2. Environment variables:

   | Variable | Production | Preview |
   |----------|------------|---------|
   | `DATA_SOURCE` | `remote` | `fixture` |
   | `DATA_BASE_URL` | `https://<DATA_DOMAIN>/v1/latest` | (unused) |
   | `REVALIDATE_SECRET` | same value as on the server | (unused) |
   | `FIXTURE_STATE` | (unset) | `estimating` |
   | `REPO_URL` | the public repo URL | same |

3. Keep the project on the free Hobby plan (personal, non-commercial use). No paid add-ons.
4. Put the production domain (and the preview URL pattern) in the server's
   `CORS_ORIGIN_REGEX`, then `infra/scripts/compose.sh up -d caddy` to apply it.

## 6. First run

```bash
ssh deploy@SERVER /srv/gta6fx/app/infra/scripts/nightly.sh
```

The first run backfills from scratch and can take much longer than a normal night. For a
one-time full history (GTA V window included), run the backfill first:

```bash
ssh deploy@SERVER "/srv/gta6fx/app/infra/scripts/compose.sh run --rm pipeline ingest cities --backfill"
```

Then check `https://<DATA_DOMAIN>/v1/latest/manifest.json`, and that the site updates within
a minute (the run calls the revalidate webhook). Work through
[launch-checklist.md](launch-checklist.md).

## Testing the infra locally

All of these run in CI (`infra` and `fullstack` jobs) and work on a laptop with Docker:

```bash
docker build -f infra/Dockerfile.pipeline -t gta6fx-pipeline:local .
```

```bash
infra/tests/compose_check.sh
```

```bash
infra/tests/caddy_test.sh
```

```bash
infra/tests/stack_test.sh gta6fx-pipeline:local
```

```bash
infra/tests/fullstack_e2e.sh gta6fx-pipeline:local
```

The stack and full-stack tests use throwaway directories and compose project names, so they
never touch a dev database.
