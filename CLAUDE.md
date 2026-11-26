# CLAUDE.md — GTA 6 Effect Tracker

You are working on a portfolio web app that estimates **whether reported US crime changed after the GTA 6 launch (2026-11-19)**. It uses causal-inference models against a counterfactual. Read `PRD.md` for the full spec and `DESIGN.md` for every UI decision. This file holds the rules you must follow on every task.

## 1. Non-negotiables

1. **Neutral framing.** The app measures change in either direction. Never write code, copy, tests, fixtures, or prompts that assume crime increased. Banned in UI copy and summaries: "caused", "causes", "proves", "because of GTA", "GTA 6 is making". Use "estimated change", "associated with", "no detectable change".
2. **Every estimate ships with its interval, verdict, and data-through date.** No bare point estimates anywhere: API, UI, or summaries.
3. **OpenAI only, batch only.** AI summaries use the OpenAI API (`OPENAI_API_KEY`, `OPENAI_MODEL`) inside the nightly pipeline. Never call any LLM from `apps/web`, and never call one per visitor. Do not add the Anthropic SDK to the product.
4. **Budget ≤ $5/month.** Don't add paid services, extra VPSs, managed databases, or Vercel features beyond Hobby. If a task seems to need one, stop and say so.
5. **Tests in every change.** No PR or prompt step is done without new or updated tests that pass. Unit tests never touch the network.
6. **The web app reads only published JSON.** `apps/web` never talks to Postgres or the pipeline directly.
7. **No IP misuse.** No Rockstar/Take-Two/GTA logos, cover art, fonts, or screenshots. No Apple logos or marks. Font is **Inter**, not SF Pro. Footer keeps the non-affiliation disclaimer.
8. **Privacy.** Only aggregated counts leave the VPS. Never publish incident rows, addresses, or coordinates of incidents.
9. **Secrets.** Never commit `.env*` files (only `.env.example`). Never print secrets in logs or test output.

## 2. Repository map

```
.
├── PRD.md  CLAUDE.md  PROMPTS.md  DESIGN.md
├── docs/                      # deploy.md, runbook.md, budget.md, launch-checklist.md, generated reports (city-verification.md, gtav-findings.md, fbi-sanity.md), screenshots/
├── contracts/                 # pydantic models = source of truth for published JSON
│   ├── gta6fx_contracts/      # python package (imported by pipeline)
│   ├── schema/                # generated JSON Schema (committed)
│   ├── scripts/               # build_fixtures.py (seeded fixture builder)
│   └── fixtures/              # canonical bundles: pre_launch, collecting, estimating, gtav; series/ (estimating), {collecting,pre_launch,gtav}/series/; manifest
├── pipeline/
│   ├── src/gta6fx/
│   │   ├── cli.py             # `gta6fx` Typer CLI
│   │   ├── config/            # settings, cities.yaml (+ generated cities.verified.yaml), offenses.yaml, population.csv (generated), registry.py, games.py (GameConfig presets GTA6/GTAV), summaries.yaml (OpenAI price table, token cap, banned terms)
│   │   ├── cities_verify.py   # PRD §4.3 inclusion rules, verified file + report
│   │   ├── sources.py         # data-source attribution registry (bundle.sources)
│   │   ├── db/                # SQLAlchemy models, records, repository Protocols + postgres/memory impls, migrations/
│   │   ├── ingest/            # http.py, base.py (CityAdapter + DatasetProbe), socrata, arcgis, sql_portals (ckan, carto), adapters.py, archive.py (raw Parquet), city_ingest.py; rtci.py, fbi.py, census.py, national.py, trends.py
│   │   ├── transform/         # mapping.py (offense map), aggregation, sanity.py (FBI check), calendar.py (features, pre/post split, app status), granularity.py, did_panel.py (Model C panel from repos)
│   │   ├── models/            # common.py, its.py, bsts.py, did.py, placebo.py, pooling.py, verdict.py
│   │   ├── summarize/         # units.py (SummaryUnit from results), openai_client.py, prompts.py (PROMPT_VERSION), validator.py (grounding), templates.py (fallbacks), service.py (cache + budget), config.py
│   │   ├── publish/           # bundle.py (ResultsBundle + series + manifest from ResultsRepo), atomic.py (runs/{run_id} + latest symlink swap, keep 7), revalidate.py (ISR webhook, healthcheck pings)
│   │   ├── analyze.py         # game-agnostic analysis: A/B/C, placebos, pooling, verdicts -> ResultsRepo
│   │   ├── publish_text.py    # neutral plain-text/Markdown formatting of estimates (CLI, findings reports)
│   │   └── orchestrate.py     # nightly run graph (run_nightly with injected deps; live_deps wires the real ones)
│   ├── scripts/               # demo_bsts.py (Model A on one synthetic series)
│   └── tests/                 # unit/, integration/, fixtures/http/<adapter>/<city>.json (recorded HTTP), synthetic/ (generators.py: seeded NB counts with known effects; runners.py: parallel sims, multi-city + placebo runners; panel.py: city x week DiD panels)
├── apps/web/                  # Next.js App Router + TS + Tailwind v4
│   ├── app/                   # routes: /, /city/[slug], /gta-v, /methodology, /about, /api/revalidate
│   ├── components/            # design-system/ (GlobalNav, LocalNav, pills, PriceCapsule, FeatureTile, CarbonPanel, PaleCard, NewMarker, VerdictBadge, MethodsAgreementBadge), charts/ (CounterfactualChart, EventStudyChart, PlaceboHistogram, CityForestPlot; useChartWidth, ChartTooltip/SrTable), map/ (UsMap server shell + MapInteractive client dots/tooltip/table + MapLegend), sections/ (SiteFooter, Headline, OffenseGrid, CityTable, Panels: ResultsPanels + Counterfactual/Offenses/Cities/Exposure/Placebo panels, GtavTeaser)
│   ├── lib/                   # data.ts ('use cache' + cacheTag "bundle"; remote|fixture), format.ts, copy.ts (banned terms), map.ts (projection, state paths, exposure ramp, dot encoding), charts.ts (ticks, nearest point, series shape, baselines), revalidate.ts, site.ts, generated/ (types + zod)
│   ├── scripts/               # gen-contracts.mjs (JSON Schema → lib/generated/{types,zod}.ts)
│   └── tests/                 # vitest unit/component, playwright e2e
├── infra/                     # docker-compose.yml (dev db), Dockerfile.pipeline, docker-compose.prod.yml, Caddyfile, prod.env.example, systemd/ (nightly + backup timers), scripts/ (bootstrap, deploy, nightly, backup, rollback, compose), tests/ (compose_check, caddy_test, stack_test, fullstack_e2e)
└── .github/workflows/         # ci.yml (python, integration, contracts, web, infra, fullstack), deploy-pipeline.yml (GHCR build + SSH deploy after CI on main)
```

## 3. Commands

```bash
# Python (from repo root; uv workspace)
uv sync                                   # install
uv run ruff check . && uv run ruff format --check .
uv run mypy pipeline/src contracts
uv run pytest -q                          # all python tests (no network; skips integration + slow)
uv run pytest -m integration              # needs local Postgres (docker compose up db); uses throwaway DBs
uv run gta6fx db upgrade                  # apply Alembic migrations (DATABASE_URL or local compose DB)
uv run gta6fx db current                  # show current vs head revision
uv run gta6fx db downgrade -1             # revert one migration
uv run gta6fx cities verify               # LIVE: apply PRD §4.3 rules; writes cities.verified.yaml + docs/city-verification.md
uv run gta6fx cities verify --city denver # LIVE: check one city, print only
uv run gta6fx ingest cities              # LIVE: incremental pull (last date - 60d re-pull) -> raw Parquet + daily_counts
uv run gta6fx ingest cities --city chicago --backfill   # LIVE: full history (2011 if GTA V eligible), resumable
uv run gta6fx ingest cities --backfill --since 2011-01-01 --until 2013-12-31 --city chicago  # LIVE: bounded GTA V window (no freshness row)
uv run gta6fx ingest national            # LIVE: RTCI monthly (skips if fetched this month; --force) + Census population
uv run gta6fx ingest national --fbi      # LIVE: + FBI CDE annual counts (FBI_API_KEY) and docs/fbi-sanity.md
uv run gta6fx ingest census --refresh    # LIVE: rebuild config/population.csv from Census PEP
uv run gta6fx ingest trends              # LIVE: Google Trends by state, pre/post windows (6-day cache, <=10 requests)
uv run gta6fx ingest trends --from-csv geoMap.csv --game GTAV --window post  # manual import (docs/trends-manual-import.md)
uv run pytest -m slow                     # full-size statistical simulations (~13 min; BSTS + placebos use all cores)
uv run python pipeline/scripts/demo_bsts.py --effect -0.10   # Model A demo on a synthetic series
uv run gta6fx analyze --game GTAV --report docs/gtav-findings.md   # Models A/B/C + placebos + verdicts -> model_results (+ findings doc)
uv run gta6fx summarize --game GTAV --run-id <RUN_ID>   # summaries for a run (OpenAI if key+model set; cached; budget-capped)
uv run gta6fx summarize --game GTAV --no-ai              # deterministic templates only, no OpenAI calls
uv run gta6fx --help                      # CLI
uv run gta6fx run nightly                 # LIVE: ingest -> models -> summaries -> atomic publish -> revalidate
uv run gta6fx run nightly --dry-run --skip-ingest   # writes the tree to PUBLISH_DIR (default ./publish); no OpenAI/revalidate/healthcheck
python -m http.server -d publish 8000     # serve the published tree locally (http://localhost:8000/latest/bundle.json)
uv run gta6fx contracts export            # regenerate JSON Schema + TS/Zod types (needs apps/web installed)
uv run gta6fx contracts export --check    # CI: fail if schema/TS/Zod are out of sync
uv run python contracts/scripts/build_fixtures.py  # rebuild canonical fixtures (seeded, synthetic)

# Web
pnpm -C apps/web install
pnpm -C apps/web lint && pnpm -C apps/web typecheck
pnpm -C apps/web test                     # vitest
pnpm -C apps/web test:e2e                 # playwright (fixture data): 3 builds/servers, one per app state (estimating :3100 runs all specs; collecting :3101 + pre_launch :3102 run hero*.spec.ts)
pnpm -C apps/web gen:contracts            # TS/Zod only, from contracts/schema (export calls this)
pnpm -C apps/web lhci                     # Lighthouse CI (mobile) on the existing fixture build in .next: perf >= 0.90, a11y >= 0.95; reports in apps/web/.lighthouseci (never uploaded)
DATA_SOURCE=fixture FIXTURE_STATE=estimating pnpm -C apps/web dev

# Local infra
docker compose -f infra/docker-compose.yml up -d db
docker build -f infra/Dockerfile.pipeline -t gta6fx-pipeline:local .   # pipeline image
infra/tests/compose_check.sh              # prod compose: config + safety properties (db internal, one-shot pipeline)
infra/tests/caddy_test.sh                 # Caddyfile: CORS, cache headers, 404s (Docker)
infra/tests/stack_test.sh gta6fx-pipeline:local     # deploy.sh/nightly.sh/rollback.sh/backup.sh on a throwaway prod stack
infra/tests/fullstack_e2e.sh gta6fx-pipeline:local  # image -> dry run -> Caddy -> Playwright (E2E_REMOTE=1, DATA_SOURCE=remote)
shellcheck infra/scripts/*.sh infra/tests/*.sh

# On the VPS (docs/deploy.md, docs/runbook.md)
sudo bash infra/scripts/bootstrap.sh --pubkey FILE   # idempotent server setup
/srv/gta6fx/app/infra/scripts/deploy.sh <sha>       # pull image tag + migrate (also rollback of the image)
/srv/gta6fx/app/infra/scripts/nightly.sh [flags]    # what the 09:00 UTC timer runs
/srv/gta6fx/app/infra/scripts/rollback.sh <run_id>  # repoint latest + revalidate
```

If a command in this list doesn't exist yet, create it as part of the task that needs it, and update this section.

## 4. Conventions

### Python
- Python 3.12, `uv` workspace, `ruff` (lint + format, line length 100), `mypy --strict` on `pipeline/src` and `contracts`.
- Pydantic v2 for all config and I/O shapes. `pydantic-settings` for env.
- `httpx` for HTTP with a shared client factory (timeouts, retries with exponential backoff + jitter on 429/5xx, `User-Agent: gta6-effect-tracker (+<repo url>)`, ≤ 2 concurrent requests per host).
- Storage behind repository interfaces (`DailyCountsRepo`, `ResultsRepo`, …) so DuckDB/R2 can replace Postgres later (PRD §10 fallback).
- Models are pure functions: `fit(series, features, config) -> ModelResult`. No DB or HTTP inside `models/`.
- Determinism: every stochastic step takes a `seed` from config.
- Dates: always `datetime.date` for daily series, in the city's local date of **occurrence**. UTC timestamps for run metadata.
- Logging: `structlog` JSON. Never log secrets or raw incident rows.

### TypeScript / Web
- Next.js App Router, React Server Components by default. Client components only for interactivity (map tooltips, sorting, toggles).
- Tailwind v4 `@theme` built from DESIGN.md tokens. **No raw hex values in components.** Use tokens only.
  Tokens live in `app/globals.css` only. `--spacing` is 1px, so spacing utilities read in pixels (`p-16` = 16px). Radii/shadows/text use DESIGN.md names (`rounded-cards`, `shadow-subtle`, `text-display`).
- Cache Components is on (`next.config.ts`): published data is read with `'use cache'` + `cacheLife` + `cacheTag("bundle")` in `lib/data.ts`, not `fetch(..., { next })`. `revalidateTag` takes two args (`"bundle", "max"`). Dynamic routes have no `dynamicParams`; `/city/[slug]` uses `ensureStatic = "navigation"` + `instant = false` so unknown slugs return a real 404. Read `apps/web/node_modules/next/dist/docs/` before using a Next API (see apps/web/AGENTS.md).
- Charts: visx (`@visx/scale` + `@visx/shape`; axes drawn by hand). Charts are client components sized by `useChartWidth` (ResizeObserver, fixed height, `FIT` style for first paint) so labels stay at real pixel size; each has an aria summary and an `SrTable`. Map: d3-geo `geoAlbersUsa` + `us-atlas` states TopoJSON rendered as SVG. State paths are computed on the server (`lib/map.ts`); only `MapInteractive` hydrates, so d3/topojson never ship to the browser.
- Types and Zod schemas are **generated** from `contracts/schema`. Never hand-edit `lib/generated/*`.
- Number formatting lives in `lib/format.ts` (signed percent with a true minus sign "−", 1 decimal, intervals "−3.8% to +1.5%").
- All user-facing strings that describe results go through `lib/copy.ts`, which enforces the banned-terms list.

### Design (summary; DESIGN.md wins on conflict)
- Surfaces: Obsidian `#000` hero/stage → Graphite nav → Carbon `#1d1d1f` panels → White comparison cards (rare).
- Text: Porcelain `#f5f5f7` headlines on dark, Ash `#86868b` support copy. Never default to pure white for headlines.
- Radii: 28px cards/media/tiles, 20px local nav, pills 9999px/170px, inputs 980px. **No shadows** except 1px keylines.
- Apple Blue `#0071e3` filled pills only for primary CTAs. Electric Link `#2997ff` for links on dark.
- Data colors: decrease = Electric Link `#2997ff`, no change = Ash `#86868b`, increase = Optical Yellow `#ffd500`. Launch marker = Optical Yellow 1px. Exposure choropleth = Steel → Porcelain ramp. Never rely on color alone.
- Copper New `#b64400` only for small "Updated"/"New" text labels; on dark surfaces use `copper-new-on-dark` (`#d9620f`), because `#b64400` on black is 3.8:1, below WCAG AA.
- Hero order on `/`: **US map → headline number → panels.**

## 5. Testing rules

- Every prompt step adds or updates tests. A step is not done until `uv run pytest -q` and `pnpm -C apps/web test` are green and lint/type-check pass.
- **No network in unit tests.** Use recorded fixtures (`respx` for httpx; JSON/CSV files in `pipeline/tests/fixtures/`). Integration tests may use the local Docker Postgres only and are marked `@pytest.mark.integration`.
- **Statistical models are tested on synthetic data** (`pipeline/tests/synthetic/generators.py`) with known injected effects, covering coverage (true effect inside the 95% interval), power, and false-positive rate under the null. Use fixed seeds and keep runtime < 60s per model test file (use small `n_sims` with tolerances, plus a `@pytest.mark.slow` full version).
- Contract tests: the pipeline-generated bundle validates against JSON Schema, and the web Zod schema parses every fixture in `contracts/fixtures/`. CI fails if generated schema/types are out of sync (`gta6fx contracts export --check`).
- Copy tests: the banned-terms checker runs over `apps/web` source strings, templates, and fixture summaries.
- Web: vitest + Testing Library for components (render each app state: pre_launch, collecting, estimating). Playwright e2e on fixture data: home renders map → headline → panels in that order, city page navigation, keyboard focus on map dots, no console errors.
- Accessibility: `@axe-core/playwright` on `/`, `/city/[slug]`, `/methodology`. Zero serious/critical violations.

## 6. Definition of done (per task)
- [ ] Behavior matches the PRD section referenced by the task
- [ ] Tests added/updated and green; lint + type-check green
- [ ] No new paid dependency/service; no secrets committed
- [ ] Copy guardrails respected; intervals shown wherever estimates appear
- [ ] CLAUDE.md commands/repo map updated if you added commands or top-level folders
- [ ] Short summary of what changed and anything deferred

## 7. Environment variables

| Var | Where | Purpose |
|-----|-------|---------|
| `DATABASE_URL` | pipeline | Postgres DSN |
| `SOCRATA_APP_TOKEN` | pipeline | Higher Socrata rate limits |
| `FBI_API_KEY` | pipeline | api.data.gov key for FBI CDE |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | pipeline | Summaries (batch only) |
| `OPENAI_MONTHLY_BUDGET_USD` | pipeline | Hard cap, default `0.50` |
| `PUBLISH_DIR` | pipeline | e.g. `/srv/publish/v1` (served by Caddy) |
| `RAW_DIR` | pipeline | Raw Parquet archive root, e.g. `/srv/raw` (default `./raw`, gitignored) |
| `REVALIDATE_URL`, `REVALIDATE_SECRET` | pipeline + web | On-demand ISR |
| `DATA_BASE_URL` | web | e.g. `https://data.<domain>/v1/latest` |
| `DATA_SOURCE` (`remote`\|`fixture`), `FIXTURE_STATE` | web | Local dev / tests / previews |
| `FIXTURE_DIR` | web (optional) | Fixture folder for `DATA_SOURCE=fixture` (default `../../contracts/fixtures`, relative to apps/web) |
| `HEALTHCHECK_URL` | pipeline (optional) | Run-completion ping |
| `GIT_SHA` | pipeline (optional) | Commit recorded in `model_runs` and `manifest.json` (set by the deploy; default `unknown`) |
| `REPO_URL` | pipeline + web | Contact URL in the HTTP `User-Agent` (placeholder `https://example.invalid/gta6-effect-tracker` until the public repo exists) |
| `POSTGRES_PASSWORD`, `DATA_DOMAIN`, `CORS_ORIGIN_REGEX`, `PIPELINE_IMAGE`, `PIPELINE_TAG` | VPS only (`/srv/gta6fx/.env`, template `infra/prod.env.example`) | Prod compose stack: DB password (generated by bootstrap), Caddy site + allowed origins, image to run |
| `TEST_DATABASE_URL` | tests only (optional) | Postgres used by `pytest -m integration` to create throwaway DBs (falls back to `DATABASE_URL`, then the local compose DB) |

## 8. Working style
- Read the relevant PRD section before coding. If PRD and code disagree, follow the PRD and flag the conflict. If PRD is silent, choose the simplest option and note it in your summary.
- Prefer small, composable modules over frameworks. Don't add dependencies without a reason stated in the summary.
- When verifying external sources (city datasets, RTCI download URL, Trends access, OpenAI model names), check live once, record findings in config/fixtures, and keep tests offline.
- Commit messages: Conventional Commits (`feat(pipeline): …`, `test(web): …`).
