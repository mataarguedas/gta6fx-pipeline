# GTA 6 Effect Tracker

A public, read-only web app that estimates **whether reported crime in the United States changed
after the launch of Grand Theft Auto VI** (2026-11-19): up, down, or no detectable change. Observed
crime is compared against a modeled counterfactual, and every estimate ships with an uncertainty
interval, a placebo check, and a data-freshness date.

Not affiliated with Rockstar Games or Take-Two Interactive.

- Spec: [PRD.md](PRD.md) · Agent rules: [CLAUDE.md](CLAUDE.md) · Build plan: [PROMPTS.md](PROMPTS.md)
  · UI system: [DESIGN.md](DESIGN.md)

## Layout

| Path | What |
|------|------|
| `contracts/` | Pydantic models for the published JSON (source of truth) |
| `pipeline/` | Python 3.12 pipeline and `gta6fx` CLI: ingest, model, summarize, publish |
| `apps/web/` | Next.js (App Router) site that reads only the published JSON |
| `infra/` | Docker Compose and VPS runtime config |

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
