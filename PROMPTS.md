# PROMPTS.md — Build sequence for GTA 6 Effect Tracker

Twenty self-contained prompts for Claude Code. Run them **in order**, one per session (or `/clear` between them). Each prompt says what to read, what to build, which tests are required, and when it's done. Every prompt assumes `CLAUDE.md` rules apply. In particular: **tests in every step, no network in unit tests, neutral framing, ≤ $5/month.**

Before each prompt, make sure the previous step is merged and `uv run pytest -q` + `pnpm -C apps/web test` are green.

---

## Prompt 1 — Monorepo scaffold and CI — ✅ DONE (2026-11-20)

```
Read CLAUDE.md (all) and PRD.md §8.1 and §9.

Create the monorepo skeleton exactly as in CLAUDE.md §2:
- uv workspace at root with two members: `contracts` (package gta6fx_contracts) and `pipeline` (package gta6fx, Typer CLI entry point `gta6fx`). Python 3.12. Dev deps: ruff, mypy, pytest, pytest-cov, respx, hypothesis.
- ruff + mypy --strict config in pyproject.toml. `gta6fx --version` and `gta6fx --help` work.
- apps/web: Next.js (App Router, TypeScript, pnpm), Tailwind v4, ESLint, vitest + @testing-library/react, Playwright. A placeholder home page that renders "GTA 6 Effect Tracker".
- infra/docker-compose.yml with a `db` service (postgres:16-alpine, named volume, healthcheck) for local dev.
- .gitignore, .editorconfig, .env.example (all vars from CLAUDE.md §7 with empty values), README.md (short: what it is, how to run).
- .github/workflows/ci.yml: two jobs (python: uv sync → ruff → mypy → pytest; web: pnpm install → lint → typecheck → vitest → playwright with chromium). Cache uv and pnpm.

Tests required:
- pipeline: test that the CLI `--version` and `--help` exit 0 (Typer CliRunner).
- contracts: a trivial import test.
- web: vitest render test for the placeholder page; one Playwright smoke test that loads `/` and finds the title.

Done when: all commands in CLAUDE.md §3 that exist so far run green locally, and the CI workflow file is valid (run `actionlint` if available).
```

---

## Prompt 2 — Data contract (pydantic → JSON Schema → TS + Zod) and fixtures — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §2, §4, §5 and PRD.md §5.6, §5.7, §8.2.

In contracts/gta6fx_contracts, implement pydantic v2 models for the published data contract:
- Enums: Game (GTA6, GTAV), AppStatus (pre_launch, collecting, estimating), Verdict (increase, decrease, no_detectable_change, insufficient_data), OffenseGroup (homicide, aggravated_assault, robbery, burglary, larceny_theft, motor_vehicle_theft, violent_total, property_total, all_total), SummarySource (ai, template).
- Effect (effect_pct, ci_low, ci_high, verdict, placebo_p, q_value, methods_agree, window_days, data_through, its: optional {level_pct, ci_low, ci_high}). Validators: ci_low <= effect_pct <= ci_high; verdict consistent with the interval sign (increase requires ci_low > 0, decrease requires ci_high < 0).
- Headline, ExposureState, City, CityOffense, OffenseEffect, DidResult (+ EventStudyPoint), PlaceboSummary (+ histogram bins), RtciBlock, Source, ResultsBundle, SeriesPoint, Manifest. Follow PRD §8.2 field names exactly. schema_version = "1.0.0".
- `gta6fx contracts export` CLI command (in pipeline, importing contracts) that writes JSON Schema to contracts/schema/*.json and generates apps/web/lib/generated/types.ts (json-schema-to-typescript) and apps/web/lib/generated/zod.ts (json-schema-to-zod) via a pnpm script. `--check` mode exits non-zero if outputs would change.
- Hand-author 4 canonical fixtures in contracts/fixtures/: bundle.pre_launch.json, bundle.collecting.json, bundle.estimating.json, gtav.bundle.json, plus series fixtures for national/all_total and 3 cities. Use realistic but clearly synthetic numbers. The estimating fixture must include at least one city per verdict (increase, decrease, no_detectable_change, insufficient_data), one city with methods_agree=false, and one stale city. Use plausible city names from PRD §4.3 and keep the headline result a "no_detectable_change". Don't bias fixtures toward increases.

Add the `--check` step to CI.

Tests required:
- python: every fixture validates; the invalid cases fail (interval inversion, verdict/interval mismatch, unknown offense); round-trip model → JSON → model is lossless; hypothesis property test for Effect validators.
- web: vitest test that every fixture parses with the generated Zod schema, and a deliberately broken fixture fails.
- CI: contracts export --check passes.

Done when: schema, TS types, and Zod are generated and committed; all tests green.
```

---

## Prompt 3 — Database schema, migrations, repositories — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4 (Python), PRD.md §4.4, §8.3, §10 (fallback note).

In pipeline/src/gta6fx/db:
- SQLAlchemy 2.0 typed models for every table in PRD §8.3 with the stated keys and indexes (daily_counts PK (city_slug, date, offense_group); index on (offense_group, date)).
- Alembic set up inside the pipeline package; initial migration creates all tables. `gta6fx db upgrade` and `gta6fx db current` CLI commands.
- Settings via pydantic-settings (DATABASE_URL etc. from CLAUDE.md §7).
- Repository interfaces (Protocols) + Postgres implementations: CitiesRepo, DailyCountsRepo (bulk upsert, fetch series by city/offense/date range, fetch panel), FreshnessRepo, TrendsRepo, RunsRepo, ResultsRepo, AiSummaryRepo, AiUsageRepo. Upserts use INSERT … ON CONFLICT.
- An in-memory implementation of DailyCountsRepo and ResultsRepo for unit tests (and to prove the abstraction supports the DuckDB/R2 fallback).

Tests required:
- unit: in-memory repos satisfy the same behavioral test suite (write a shared parametrized suite).
- integration (@pytest.mark.integration, local docker Postgres): migrations upgrade/downgrade cleanly; the shared repo suite passes against Postgres; bulk upsert of 100k daily rows is idempotent and finishes < 10s.
- Add an integration job to CI using a postgres service container.

Done when: `gta6fx db upgrade` works against docker compose Postgres and both unit and integration suites are green.
```

---

## Prompt 4 — Offense taxonomy, city registry, and the Socrata adapter — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4, §5 and PRD.md §4.2, §4.3, §4.4, §9 (Politeness).

Build:
- config/offenses.yaml: the offense groups from PRD §4.2 with category (violent/property/aggregate). The aggregates (violent_total, property_total, all_total) are computed, never mapped directly.
- config/cities.yaml: one entry per candidate city in PRD §4.3 with fields: slug, name, state, fips, lat, lon, adapter (socrata|arcgis|ckan|carto), dataset_ref (domain + dataset id or URL), date_field, offense_field, id_field (nullable), timezone, offense_map (source value → offense group, with regex support), history_start (expected). Leave dataset refs for non-Socrata cities as TODO; Prompt 5 fills them.
- ingest/http.py: the shared httpx client factory from CLAUDE.md §4 (timeouts, retry/backoff with jitter on 429/5xx, per-host concurrency limit, User-Agent, optional Socrata app token header).
- ingest/base.py: `CityAdapter` Protocol: `fetch(city, start: date, end: date) -> Iterator[RawIncidentBatch]` yielding pyarrow tables with normalized columns (source_id, occurred_date (local), raw_offense).
- ingest/socrata.py: SoQL paging ($limit/$offset with $order), date-range $where, selecting only needed columns, handling floating timestamps vs timezone-aware ones, and converting to the city's local occurrence date.
- transform/mapping.py: map raw_offense → offense_group using the city's offense_map; unmapped values are counted and reported (never silently dropped).

Verify live, once, which candidate cities are on Socrata and record dataset refs and field names in cities.yaml. Record 1–2 small HTTP responses per Socrata city into pipeline/tests/fixtures/http/ for offline tests.

Tests required (all offline via respx + recorded fixtures):
- paging stops correctly; date filter is inclusive; timezone conversion is correct around midnight and DST change dates.
- retry/backoff on 429 then success; gives up after max retries with a typed error.
- offense mapping: regex and exact matches; unmapped report counts.
- cities.yaml schema validation (pydantic) for every entry.

Done when: Socrata adapter tests are green and cities.yaml has verified Socrata entries.
```

---

## Prompt 5 — ArcGIS / CKAN / Carto adapters and the verify-cities command — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4, §5 and PRD.md §4.3 (inclusion rules), §4.4.

Build:
- ingest/arcgis.py (FeatureServer/MapServer query: where, outFields, resultOffset paging, epoch-ms dates), ingest/ckan.py (datastore_search_sql or datastore_search with paging), ingest/carto.py (SQL API). All implement the CityAdapter Protocol from Prompt 4 and use the shared http client.
- Verify live, once, the remaining candidate cities from PRD §4.3. Fill dataset_ref, fields, and offense_map in cities.yaml. Record small fixtures per city.
- `gta6fx cities verify` command: for each candidate, checks the PRD §4.3 rules (occurrence date present, latest occurrence ≤ 10 days old, history ≥ 2021-07-01, ≥ 4 of 6 base offense groups mappable). Also flags `gtav_eligible` if history ≥ 2011-01-01. Writes config/cities.verified.yaml (included cities + reasons for excluded ones) and a markdown report docs/city-verification.md.
- Run it for real once and commit cities.verified.yaml and the report. Target 15–25 included cities. If fewer than 15 pass, list the closest misses and why in the report. Do not loosen the rules silently.

Tests required (offline):
- each adapter: paging, date parsing, empty result, malformed row handling with recorded fixtures.
- verify logic: table-driven tests with fake adapters covering each rule pass/fail and the gtav_eligible flag.

Done when: cities.verified.yaml exists with ≥ 15 included cities (or the report justifies fewer), and all tests are green.
```

---

## Prompt 6 — Aggregation, late-data re-pulls, raw Parquet archive — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4 and PRD.md §4.4, §9 (Reliability, Privacy).

Build `gta6fx ingest cities [--city SLUG] [--since DATE] [--backfill]`:
- Incremental mode: from the last ingested date minus 60 days (re-pull window) to today.
- Backfill mode: from history_start (or 2011-01-01 for gtav_eligible cities) in monthly chunks, resumable.
- Write raw batches to `${RAW_DIR}/{city}/{yyyy}/{mm}.parquet` (zstd), replacing a month file atomically when re-pulled.
- Deduplicate on (city, source_id, offense_group); if source_id is null, use a stable SHA-256 of the normalized row.
- Aggregate to daily counts per offense group, compute violent_total, property_total, all_total, and upsert into daily_counts. Days with zero incidents must be stored as explicit zeros within the covered range.
- Write source_freshness rows (last occurrence date, rows, unmapped count, status, error).
- Failures for one city must not abort others. Exit code is non-zero if more than 30% of included cities fail.

Tests required:
- unit: dedup with and without IDs; explicit zero-filling; totals equal the sum of components; re-pull replacing a month changes counts correctly (revised data); unmapped offenses don't enter totals.
- integration: end-to-end ingest of 2 fixture cities into Postgres via fake adapters; running twice is idempotent; one failing city doesn't block the other and is recorded in source_freshness.
- privacy test: nothing incident-level is written to Postgres.

Done when: ingest works end-to-end on fixtures and against at least 2 real cities locally (manual check, documented in the PR summary).
```

---

## Prompt 7 — RTCI, FBI CDE, and Census ingestion — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4 and PRD.md §4.1, §5.6 (RTCI national).

Build:
- ingest/rtci.py: download the Real-Time Crime Index published data (verify the current download URL and terms live, once; record a trimmed fixture). Parse national (full sample) monthly counts for the offenses available and map them to our offense groups. Store in rtci_monthly with fetched_at. Respect attribution: add the source to a sources registry used later in the bundle.
- ingest/fbi.py: FBI Crime Data Explorer API client (FBI_API_KEY) to fetch annual agency-level counts for included cities' agencies (ORIs stored in cities.yaml) for sanity checks. Store in fbi_annual.
- ingest/census.py: city and state population (Census PEP; static CSV committed to config if the API is awkward). Fill cities.population and a states table.
- `gta6fx ingest national` runs RTCI (monthly cadence: skip if already fetched this month unless --force) and Census. FBI runs only with `--fbi`.
- A sanity-check function: for each city-year with both sources, compare our yearly totals vs FBI. Record the ratio in a report; warn (don't fail) if outside 0.7–1.3.

Tests required (offline): RTCI parser on fixture (including missing months); FBI client paging + API error handling via respx; Census loader; sanity-check ratio math and warning thresholds.

Done when: national ingest runs locally and the FBI sanity report is generated for at least the included cities with ORIs.
```

---

## Prompt 8 — Google Trends exposure index — ✅ DONE (2026-11-20; GTA 6 post window pending until the first complete week after launch)

```
Read CLAUDE.md §4 and PRD.md §4.5, §5.4.

Build ingest/trends.py and `gta6fx ingest trends [--game GTA6|GTAV] [--from-csv PATH]`:
- Fetch interest by US state (incl. DC) for the GTA 6 topic (fallback search term "GTA 6") for two windows: pre (8 weeks before 2026-11-19) and post (launch week through the latest complete week). Same for GTA V around 2013-09-17. Verify live, once, which access method works (official Trends API if available to you, otherwise pytrends). Keep it behind a TrendsClient Protocol.
- Heavy caching: skip if fetched within 6 days unless --force. Exponential backoff on rate limits. Max 10 requests per run.
- Manual fallback: --from-csv imports a CSV exported from the Google Trends website (document the exact export steps in docs/trends-manual-import.md).
- Store raw 0–100 interest per (game, window, state) in trends_state. Compute exposure z-scores across states for the post window (exposure used by Model C). Missing states (Trends sometimes returns 0 or null for low-volume states) get null exposure and are excluded from Model C, never imputed as 0.

Tests required (offline): parsing of recorded responses; CSV import of a fixture export; z-score computation; null handling; cache-skip logic; request budget enforcement.

Done when: trends for GTA V (2013) are stored from a real fetch or a CSV import, and the GTA 6 pre-window fetch works or is documented as pending.
```

---

## Prompt 9 — Calendar features and granularity chooser — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4 and PRD.md §3, §5.1, §4.2 (granularity rule).

Build transform/calendar.py and transform/granularity.py:
- `make_features(dates, config) -> DataFrame` with: day-of-week dummies, annual Fourier terms (K configurable, default 4), holiday indicators (US federal holidays via the `holidays` package + Halloween, Black Friday, Christmas Eve, New Year's Eve, July 4) with configurable ±1-day windows, and the pandemic indicator (2020-03-01 → 2021-06-30).
- A weekly version of the same features for weekly series.
- `choose_granularity(series, threshold=5.0) -> "daily" | "weekly"` by mean daily count over the training window; homicide is always weekly.
- `to_weekly(series)` aggregating Monday-start weeks; partial weeks at the edges are dropped and flagged.
- `split_pre_post(series, launch_date, lag_buffer_days, training_start)` returns pre, post, and the excluded lag-buffer tail. Implements the PRD §5.7 status calculation: `app_status(today, launch_date, complete_post_days, min_days=28)`.

Tests required:
- Black Friday 2026 = 2026-11-27, Thanksgiving 2026 = 2026-11-26; GTA V-era holidays for 2013 are correct.
- Fourier columns are bounded and periodic; no NaNs; feature matrix is full rank for a 3-year daily window (excluding collinear dummies).
- Granularity rule incl. the homicide override.
- split_pre_post and app_status boundaries (launch day is post; lag buffer excluded; exactly 28 days → estimating).

Done when: all calendar/granularity tests are green.
```

---

## Prompt 10 — Model B: interrupted time series (negative binomial) — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4–§5 and PRD.md §5.3, §5.1.

Build models/its.py:
- `fit_its(series, features, launch_date, config) -> ItsResult` using statsmodels GLM NegativeBinomial (estimate alpha via a NB2 MLE or a profile-likelihood step) on counts with level-change and slope-change terms plus the shared features.
- Output: level_change_pct with 95% CI (exp of coefficient), slope_change_pct_per_week with 95% CI, fit diagnostics (dispersion, convergence flag). Handle non-convergence by returning a result with a `failed` flag; never raise out of the model.
- Works on daily and weekly granularity.

Build pipeline/tests/synthetic/generators.py (shared by all model prompts):
- Generate negative-binomial daily counts with trend, weekly + annual seasonality, holiday spikes/dips, and an optional injected level effect (e.g. −10%, 0%, +10%) at a launch date. Seeded.

Tests required (synthetic, fixed seeds):
- recovers injected +10% and −10% effects: true value inside 95% CI in ≥ 90% of 50 sims (fast test uses 20 sims with tolerance; @slow uses 200).
- null effect: false-positive rate ≤ 0.08 over sims.
- a holiday spike right after launch is not mistaken for a level change when holiday features are included (and is when they're excluded, which proves the feature works).
- weekly mode works on low-count homicide-like series.

Done when: tests green and fast suite runtime < 60s.
```

---

## Prompt 11 — Model A: BSTS counterfactual (headline model) — ✅ DONE (2026-11-20)

```
Read CLAUDE.md §4–§5 and PRD.md §5.2.

Build models/bsts.py:
- `fit_bsts(series, features, launch_date, config) -> BstsResult` with statsmodels UnobservedComponents on log1p(count): local linear trend, weekly seasonal (daily mode), exogenous Fourier + holiday regressors. Fit on pre-period only (training_start → launch − 1).
- Forecast the post-period with exogenous features; produce counterfactual mean and 95% interval by simulation (config n_sims, seed), back-transformed with expm1, clipped at 0.
- Effects: average and cumulative relative effect (observed vs cf) with 95% interval from the simulated distribution; tail probability P(effect ≥ observed | null).
- Returns the per-day series (date, observed, cf_mean, cf_low, cf_high, is_post) for publishing.
- Graceful failure flag like Model B. Runtime target: < 3s per daily series of ~5 years on 2 vCPUs.

Tests required (synthetic generators from Prompt 10):
- coverage of injected −10% / 0 / +10% effects (same thresholds as Prompt 10).
- interval width shrinks as the post-period lengthens (28 vs 84 days).
- counterfactual is non-negative; series output has no gaps; is_post flags correct.
- determinism: same seed → identical output.
- performance test (@slow) for the runtime target.

Done when: tests green; a short notebook-free script `scripts/demo_bsts.py` prints a result for one synthetic series.
```

---

## Prompt 12 — Placebos, pooling, multiple comparisons, verdicts, methods agreement — ✅ DONE (2026-11-21)

```
Read CLAUDE.md §4–§5 and PRD.md §5.5, §5.6, §5.7.

Build:
- models/placebo.py: generate placebo dates (same calendar date in 2022–2025 + 20 random pre-period dates with enough lead/lag, seeded); run Model A at each; compute placebo_p = share of |placebo effect| ≥ |real effect|; histogram bins; empirical false-positive rate. Parallelize with joblib (n_jobs from config).
- models/pooling.py: DerSimonian–Laird random-effects meta-analysis of city relative effects (convert intervals → SE on the log-ratio scale), returning pooled effect, 95% CI, tau², I². Excludes stale or insufficient cities.
- models/verdict.py: Benjamini–Hochberg q-values across the city × offense grid; verdict rule exactly per PRD §5.6; methods_agree per PRD §5.6; insufficient_data rules (min pre-period length, min post days, all-zero series).
- A function assembling, per city × offense, the full Effect object from the contract package.

Tests required:
- DL pooling matches a hand-computed textbook example to 1e-6; homogeneous inputs → tau² = 0.
- BH q-values match a known reference vector.
- Verdict truth table: every combination of interval sign × q × placebo_p → expected verdict (table-driven).
- methods_agree truth table.
- Placebo dates: never within 60 days of the real launch, deterministic with seed, enough lead/lag.
- On synthetic null data across 10 fake cities, pooled verdict is no_detectable_change in ≥ 90% of sims.

Done when: tests green; Effect objects validate against the contract.
```

---

## Prompt 13 — Model C: dose-response DiD and event study — ✅ DONE (2026-11-21)

```
Read CLAUDE.md §4–§5 and PRD.md §5.4, §4.5.

Build models/did.py:
- Panel builder from DailyCountsRepo + trends exposure (city inherits state z-score; cities with null exposure excluded).
- Two-way fixed effects: log1p(count) ~ city FE + date FE + β·(post × exposure), via linearmodels PanelOLS (or statsmodels with absorbed FE), SEs clustered by state. Run per offense group and for all_total, weekly granularity by default.
- Event study: weekly leads (−8…−1, omit −1 as reference) and lags (0…12) of exposure × week. Joint Wald test of leads = pre-trend p-value.
- Output DidResult per contract: beta_pct_per_sd (100·(exp(β)−1)), CI, pretrend_p, event_study points.
- If fewer than 8 states have both exposure and included cities, return insufficient_data.

Tests required (synthetic panel generator: 20 cities in 12 states with random exposure):
- recovers an injected dose-response effect (true β inside CI ≥ 90% of sims, fast/slow split).
- null β: false-positive rate ≤ 0.08.
- a national shock on Thanksgiving (all cities) is absorbed by date FE (β unaffected).
- an injected differential pre-trend is detected (pretrend_p < 0.05 in most sims).
- insufficient-data guard.

Done when: tests green and runtime of a 20-city weekly panel < 10s.
```

---

## Prompt 14 — GTA V (2013) historical analysis — ✅ DONE (2026-11-21; Model C insufficient for GTA V: 6 eligible cities in 6 states < 8)

```
Read CLAUDE.md §4–§5 and PRD.md §1.1 (G4), §3, §4.3 (gtav_eligible), §7.1 (/gta-v).

Make the analysis game-agnostic and run it for GTA V:
- A GameConfig (game, launch_date, training_start, windows, trends windows) with presets GTA6 (2026-11-19, training_start 2021-07-01) and GTAV (2013-09-17, training_start 2011-01-01, placebo years 2010–2012 where data exist, pandemic indicator irrelevant).
- `gta6fx analyze --game GTAV` runs Models A, B, C, placebo, pooling, and verdicts over gtav_eligible cities and writes results to ResultsRepo under game=GTAV. Status is always "estimating" for GTA V.
- Backfill gtav_eligible cities from 2011 (Prompt 6 backfill mode) and GTA V trends (Prompt 8) for real, locally.
- Write docs/gtav-findings.md summarizing results neutrally (numbers + intervals + verdicts only, no interpretation beyond the verdict wording).

Tests required:
- GameConfig presets produce correct windows and placebo dates.
- `analyze` end-to-end on a 3-city fixture dataset for both games (in-memory repos) produces contract-valid results.
- regression test: the GTA6 run is unaffected by the presence of GTAV data in the same repo.

Done when: real GTA V results exist locally and the findings doc is committed.
```

---

## Prompt 15 — OpenAI summaries: grounded, cached, budget-capped — ✅ DONE (2026-11-21; live run with a real key on the GTA V results pending)

```
Read CLAUDE.md §1 (rule 3), §4–§5 and PRD.md §6, §5.8.

Build pipeline/src/gta6fx/summarize/:
- openai_client.py: thin wrapper over the official `openai` Python SDK using OPENAI_API_KEY and OPENAI_MODEL (verify current small-model names live, once; set the .env.example default accordingly). Use structured outputs / JSON-schema response format: {"summary": string}. Timeouts and 2 retries. Record tokens and estimated cost per call (price table in config, editable).
- prompts.py: versioned prompt templates (PROMPT_VERSION constant) for headline, city, and GTA V. System prompt states the language guardrails from PRD §5.8 and that only provided numbers may be used. Input is only the structured numeric result JSON.
- validator.py: grounding checks from PRD §6 (numbers ⊆ input after normalization incl. "−" vs "-" and rounding to 1 decimal; banned terms; verdict wording matches; ≤ 60 words).
- templates.py: deterministic fallback summaries for every verdict/status (pre_launch, collecting, and each verdict).
- service.py: `summarize(unit) -> Summary(text, source)`. Cache key = sha256(PROMPT_VERSION + model + canonical input JSON); check AiSummaryRepo first. Enforce OPENAI_MONTHLY_BUDGET_USD via AiUsageRepo (month-to-date); over budget or missing key or any error or validator failure → template. `--no-ai` flag forces templates.

Tests required (no network; mock the SDK):
- cache hit avoids calls; changed input → new call.
- budget cap: once month-to-date ≥ cap, no calls are made.
- validator: rejects an invented number, a banned term ("caused"), a verdict mismatch, >60 words; accepts a correct summary.
- fallback templates produce text for every status × verdict and pass the validator themselves.
- the web app contains no OpenAI/LLM imports (static grep test over apps/web).

Done when: tests green; a manual run with a real key on the GTA V results produces validated summaries (note cost in the PR summary).
```

---

## Prompt 16 — Orchestrator, bundle publishing, revalidation webhook — ✅ DONE (2026-11-21; CLI dry run against local Postgres pending Docker)

```
Read CLAUDE.md §2, §4 and PRD.md §8 (diagram), §8.2, §9.

Build:
- orchestrate.py + `gta6fx run nightly [--dry-run] [--skip-ingest] [--no-ai]`: run graph ingest cities → ingest national (monthly cadence) → trends (weekly cadence) → for each game: features → models A/B/C → placebo → pooling/verdicts → summaries → publish. Create a model_runs row (run_id, git SHA from env, config hash), mark failed on any exception, and never publish on failure.
- publish/bundle.py: build ResultsBundle, series files, gtav bundle, and manifest from ResultsRepo; validate every file against the contract before writing.
- publish/atomic.py: write to ${PUBLISH_DIR}/runs/{run_id}/, then atomically repoint ${PUBLISH_DIR}/latest (symlink swap via rename). Keep the last 7 runs, delete older.
- publish/revalidate.py: POST to REVALIDATE_URL with REVALIDATE_SECRET header; failure is logged, not fatal.
- Optional HEALTHCHECK_URL ping (start/success/fail).
- Status logic from Prompt 9: before 2026-11-19 → pre_launch; < 28 complete post days → collecting (no verdicts, headline shows day count; series still published); else estimating.

Tests required:
- dry-run end-to-end with in-memory repos and fake adapters produces a full, contract-valid publish tree (in a tmp dir).
- a model failure mid-run → run marked failed, `latest` still points to the previous run.
- retention keeps exactly 7 runs.
- status transitions at boundary dates (freeze time with time-machine or freezegun).
- revalidate failure doesn't fail the run; secret header is sent; secret never appears in logs (caplog assertion).
- no incident-level fields exist anywhere in the publish tree (schema + grep test).

Done when: `uv run gta6fx run nightly --dry-run` works locally and the published tree can be served by `python -m http.server` for the web app to consume.
```

---

## Prompt 17 — Web foundation: design tokens, primitives, layout, data layer — ✅ DONE (2026-11-21)

```
Read CLAUDE.md §4 (TypeScript/Web, Design), DESIGN.md (all), PRD.md §7.1, §7.3, §8.4.

Build in apps/web:
- Tailwind v4 @theme from DESIGN.md "Quick Start" tokens (colors, type scale with leading + tracking, spacing, radii, shadows-as-keylines). Inter via next/font with the tracking values. No raw hex in components (add an ESLint rule or a test that greps components/ for #[0-9a-f]{3,6}).
- components/design-system/: GlobalNav (44px), LocalNav (sticky, Graphite, 20px radius, 1px keyline), BluePill, OutlinedPill, PriceCapsule (the "Dark Pricing Capsule"), FeatureTile (black, 28px, centered metric), CarbonPanel (Carbon with 28px corners), PaleCard, NewMarker (Copper text only), VerdictBadge (text + icon + color, never color alone), MethodsAgreementBadge.
- lib/format.ts (signed % with true minus "−", intervals, dates "Dec 14, 2026") and lib/copy.ts (verdict phrases, status phrases, banned-terms guard that throws in dev/test).
- lib/data.ts: getBundle(), getSeries(scope, offense), getGtavBundle(), getManifest(). Remote mode: fetch DATA_BASE_URL with revalidate 21600 and tag "bundle"; validate with generated Zod; on failure throw so ISR keeps the last good page. Fixture mode: import from contracts/fixtures by FIXTURE_STATE.
- app/api/revalidate/route.ts: POST, constant-time secret compare, revalidateTag("bundle"), 401 otherwise.
- Root layout with GlobalNav + footer (sources, last run, non-affiliation disclaimer, repo link). Route stubs for /, /city/[slug], /gta-v, /methodology, /about.

Tests required:
- component tests for every primitive (renders, accessible name, correct token classes).
- format.ts and copy.ts unit tests (incl. banned-terms rejection).
- data.ts: fixture mode for all 3 states; remote mode with mocked fetch (valid, invalid → throws).
- revalidate route: 401 without/with wrong secret, 200 with the right one.
- no-raw-hex test; Playwright: layout renders with no console errors.

Done when: `DATA_SOURCE=fixture FIXTURE_STATE=estimating pnpm dev` shows the shell with nav, footer, and stub routes, and all tests are green.
```

---

## Prompt 18 — Home hero: US map → headline number — ✅ DONE (2026-11-26)

```
Read DESIGN.md (Hero Product Stage, Dark Pricing Capsule, Do's and Don'ts), CLAUDE.md §4 (Design: data colors), PRD.md §7.2 items 1–4, §7.3, §7.4, §5.7.

Build the top of `/` in this exact order: LocalNav → Hero stage with the US map → headline number block. All on Obsidian.

Map (components/map/UsMap.tsx):
- SVG with d3-geo geoAlbersUsa + us-atlas states-10m TopoJSON (bundled locally, not fetched at runtime). Responsive viewBox.
- State fill = exposure interest_post on a Steel→Porcelain ramp (pre_launch uses interest_pre with a label saying so). Null exposure = hatched pattern + "No data" in the legend.
- City dots at lat/lon: radius ∝ sqrt(population); fill from verdict/effect: Electric Link (decrease), Ash (no detectable change / insufficient), Optical Yellow (increase). Stale cities: hollow outline + reduced opacity. In pre_launch/collecting, dots are neutral Porcelain outlines (no verdict colors).
- Legends for both encodings. Tooltip on hover and focus (name, verdict text, effect %, interval, data-through). Dots are focusable buttons in descending population order; Enter navigates to /city/[slug]. "View as table" toggle renders an accessible table.
- Product label above the map (32px/600 "GTA 6 Effect Tracker") + NewMarker "Updated {date}".

Headline block (components/sections/Headline.tsx):
- estimating: display number (80px/600, 96px ≥1440px, −1.2px/−1.44px tracking) of headline.effect_pct; statement line; PriceCapsule with "95% interval … · {verdict}"; summary text (Ash) with a tiny "AI summary" / "Auto summary" note based on source; MethodsAgreementBadge.
- collecting: display "Day N of 28", statement "Collecting post-launch data. Estimates appear after 28 complete days.", no verdict.
- pre_launch: countdown to 2026-11-19 (server-rendered date math, no ticking animation), plus a BluePill to /gta-v.
- prefers-reduced-motion respected (no count-up animation at all is fine).

Tests required:
- component tests for all 3 states (snapshot-free: assert text, order, aria).
- color mapping function table test (verdict × stale × status → token).
- keyboard: focus order of dots, Enter navigation (Playwright).
- order test: map appears before the headline number in DOM and visually (Playwright bounding boxes).
- axe: zero serious/critical violations on `/` for each fixture state.

Done when: the hero matches DESIGN.md (manual screenshot check at 390px, 1024px, 1440px; attach screenshots to the PR) and tests are green.
```

---

## Prompt 19 — Panels and secondary pages — ✅ DONE (2026-11-26)

```
Read DESIGN.md (Highlights Media Frame, Feature Metric Tile, Upgrade Comparison Panel, Pale Comparison Card), PRD.md §7.1, §7.2 item 5–6, §5.6, §5.8. Load the dataviz skill guidance if available before writing chart code.

Build with visx in components/charts/ and components/sections/:
- CounterfactualChart: observed line (Porcelain), counterfactual mean (Ash dashed), 95% band (Steel, low opacity), launch marker (Optical Yellow 1px + label "GTA 6 launch"), lag-buffer days shaded and labeled "Incomplete recent data". Accessible: aria summary + hidden table.
- OffenseGrid: FeatureTiles per offense group (effect %, interval, VerdictBadge). Collecting/pre_launch show baseline averages instead.
- CityForestPlot + sortable CityTable (effect, interval, verdict, q, placebo p, methods agree, data-through). Methods-disagree rows are flagged.
- ExposurePanel: DiD beta per SD with interval + EventStudyChart (leads/lags with intervals, reference week marked, pretrend_p shown with plain-English note).
- PlaceboPanel: histogram of placebo effects with the real effect marked; false-positive rate text.
- GtavTeaser: PaleCard linking to /gta-v (Cobalt Link on white).
- Pages: /city/[slug] (header, summary, CounterfactualChart for all_total, OffenseGrid, per-offense charts, freshness), generateStaticParams from the bundle; /gta-v (same home layout fed by the GTA V bundle, no countdown/collecting states); /methodology (static MDX explaining Models A/B/C, placebo, pooling, verdict rule, limitations, glossary; numbers pulled from the bundle where referenced); /about (sources + attribution from bundle.sources, disclaimers, author, repo).
- Home: assemble panels under the headline in Carbon bands with 24px section gaps, no shadows.

Tests required:
- each chart: renders with fixture series, handles empty/short series, exposes accessible summary.
- table sorting, methods-disagree flag, stale city rendering.
- copy guardrail test over all rendered page text for each fixture state (no banned terms).
- Playwright: navigate home → city → back; /gta-v renders; /methodology anchors work; axe zero serious/critical on all routes.
- Lighthouse CI (mobile) on fixture build: performance ≥ 90, accessibility ≥ 95 (add @lhci/cli to CI with these budgets).

Done when: all pages render for all fixture states and tests + Lighthouse budgets pass.
```

---

## Prompt 20 — Infrastructure, deployment, and launch checklist — 🟡 BUILT, LAUNCH PENDING (2026-11-26; infra, CI, and docs done and tested; budget ≤ $5 not confirmed, no VPS yet: see docs/budget.md, docs/launch-checklist.md)

```
Read CLAUDE.md §1 (rules 4, 8, 9), §7 and PRD.md §8, §9, §10.

Build infra/ and deploy:
- infra/Dockerfile.pipeline (python:3.12-slim, uv, non-root user, slim layers).
- infra/docker-compose.prod.yml: postgres:16 (internal network only, volume, healthcheck, tuned for ~2–4 GB RAM), pipeline (one-shot, not a daemon), caddy (serves ${PUBLISH_DIR} at https://data.<domain>/v1/ with CORS allowing only the Vercel domains, Cache-Control: public, max-age=300 for latest, immutable for runs/{run_id}, gzip/zstd).
- infra/systemd/: gta6fx-nightly.service + .timer (09:00 UTC daily, Persistent=true), gta6fx-backup.service + .timer (pg_dump -Fc, keep 7).
- infra/scripts/bootstrap.sh (idempotent): create deploy user, SSH keys only, ufw 22/80/443, unattended-upgrades, Docker install, directories, .env from template with 600 perms. Document in docs/deploy.md.
- .github/workflows/deploy-pipeline.yml: on push to main (paths pipeline/**, contracts/**, infra/**) after CI passes → build image → push to GHCR → SSH (secrets: host, user, key) → docker compose pull && migrate (gta6fx db upgrade). No secrets echoed.
- Vercel: apps/web as root dir, env vars (DATA_BASE_URL, REVALIDATE_SECRET, DATA_SOURCE=remote); preview deployments use DATA_SOURCE=fixture. Document in docs/deploy.md.
- docs/budget.md: actual monthly costs (Hetzner instance chosen + price verified on the day, OpenAI cap, $0 items) and confirmation it is ≤ $5; describe the PRD §10 fallback and the exact steps to switch if needed.
- docs/runbook.md: rerun a failed night, roll `latest` back to a previous run, rotate secrets, add/remove a city, restore from backup.

Tests required:
- shellcheck on all scripts; hadolint on the Dockerfile; `docker compose config` validation in CI.
- a CI job that builds the pipeline image and runs `gta6fx run nightly --dry-run --no-ai` inside it against a Postgres service container, then serves the publish dir with Caddy and runs the Playwright suite with DATA_SOURCE=remote pointed at it (full-stack e2e).
- Caddy config test: CORS rejects an unknown origin; latest has max-age=300.

Launch checklist (complete and tick in docs/launch-checklist.md):
- [ ] VPS bootstrapped; first real nightly run succeeded; `latest` populated
- [ ] Revalidation webhook updates the live site within a minute of publish
- [ ] OpenAI usage limit set in the dashboard to match OPENAI_MONTHLY_BUDGET_USD
- [ ] Healthcheck ping configured (optional)
- [ ] Monthly cost confirmed ≤ $5 in docs/budget.md
- [ ] Non-affiliation disclaimer, sources, and attribution visible
- [ ] Lighthouse and axe budgets pass on production
- [ ] README updated with live URL, screenshots, architecture diagram, and methodology link (portfolio-ready)

Done when: the production site is live with real data in the correct app state, and the checklist is complete.
```
