# GTA 6 Effect Tracker

A public, read-only web app that estimates **whether reported crime in the United States changed
after the launch of Grand Theft Auto VI** (2026-11-19): up, down, or no detectable change. Observed
crime is compared against a modeled counterfactual, and every estimate ships with an uncertainty
interval, a placebo check, and a data-freshness date.

Not affiliated with Rockstar Games or Take-Two Interactive.

**Live site:** not launched yet (see [docs/launch-checklist.md](docs/launch-checklist.md)) ·
**How it works:** [methodology](apps/web/app/methodology/page.tsx) (rendered at `/methodology`)

![Home page: US map of search interest with city estimates, then the headline estimate](docs/screenshots/prompt-19/home-1440.png)

## How it works

```
City open-data portals, RTCI, FBI CDE, Google Trends, Census
        │ nightly at 09:00 UTC (systemd timer on a small VPS)
        ▼
gta6fx pipeline (Docker): ingest → daily counts (Postgres) → Models A/B/C → placebos,
pooling, verdicts → grounded summaries (OpenAI, cached, capped) → atomic publish
        │ static JSON: runs/{run_id}/ + latest → Caddy (https://data.<domain>/v1/)
        ▼
Next.js on Vercel (Hobby): server-side fetch, Zod-validated, ISR + revalidate webhook
```

- **Model A** (headline): structural time-series counterfactual per city and offense.
- **Model B**: negative binomial interrupted time series, as a cross-check.
- **Model C**: dose-response difference-in-differences on state search interest, with an
  event-study pre-trend test.
- Every estimate is checked against placebo launch dates and corrected for multiple
  comparisons; a change is reported only when all checks agree. The same pipeline runs on
  the GTA V launch (2013) as a historical analog.

Deploying: [docs/deploy.md](docs/deploy.md) · Operations: [docs/runbook.md](docs/runbook.md) ·
Costs: [docs/budget.md](docs/budget.md)

- Spec: [PRD.md](PRD.md) · Agent rules: [CLAUDE.md](CLAUDE.md) · Build plan: [PROMPTS.md](PROMPTS.md)
  · UI system: [DESIGN.md](DESIGN.md)

## Layout

| Path | What |
|------|------|
| `contracts/` | Pydantic models for the published JSON (source of truth) |
| `pipeline/` | Python 3.12 pipeline and `gta6fx` CLI: ingest, model, summarize, publish |
| `apps/web/` | Next.js (App Router) site that reads only the published JSON |
| `infra/` | Pipeline Dockerfile, production compose, Caddy, systemd timers, VPS scripts, infra tests |
| `docs/` | Deploy guide, runbook, budget, launch checklist, generated reports, screenshots |

## Requirements

Python 3.12 via [uv](https://docs.astral.sh/uv/), Node ≥ 20.9 with pnpm 10, Docker (for Postgres).

## Run

```bash
uv sync
uv run pytest -q
uv run gta6fx --help
```

```bash
pnpm -C apps/web install
pnpm -C apps/web test
pnpm -C apps/web dev
```

```bash
docker compose -f infra/docker-compose.yml up -d db
```

The full command list is in [CLAUDE.md §3](CLAUDE.md).
