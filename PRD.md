# PRD — GTA 6 Effect Tracker

**Owner:** Emmanuel (S&HWARE) · **Type:** Portfolio project · **Status:** Draft v1 · **Date:** 2026-11-18
**Companion files:** `CLAUDE.md` (agent rules), `PROMPTS.md` (build sequence), `DESIGN.md` (UI system)

---

## 1. Summary

GTA 6 Effect Tracker is a public, read-only web app that estimates **whether reported crime in the United States changed after the launch of Grand Theft Auto VI** (PS5 / Xbox Series X|S, **2026-11-19**). It compares observed crime against a modeled counterfactual ("what crime would have looked like without the launch") and reports the estimated change with uncertainty intervals: up, down, or no detectable change.

The app does **not** presuppose an increase. Its value as a portfolio piece is methodological honesty: a real causal-inference pipeline, a clean data contract, and an exhibition-quality UI.

### 1.1 Goals
- G1. Estimate post-launch change in reported crime nationally and for 15–25 large US cities, by offense group, with credible intervals.
- G2. Use three complementary methods (BSTS counterfactual, interrupted time series, dose-response difference-in-differences) and show where they agree.
- G3. Validate every estimate against placebo launch dates so users can see how often "effects" appear by chance.
- G4. Re-run the same pipeline on the **GTA V launch (2013-09-17)** as a historical analog that has results on day one.
- G5. Present everything in a dark, gallery-style UI that follows `DESIGN.md`.
- G6. Run for **≤ US$5/month total**.

### 1.2 Non-goals
- No claims about individual behavior or psychology. This measures aggregate reported crime only.
- No user accounts, saved views, alerts, or comments.
- No real-time (sub-daily) updates.
- No state-level crime estimates (states appear only as the exposure layer on the map).
- No weather covariates (explicitly out of scope for v1).
- No languages other than English.

### 1.3 Success criteria
- Nightly pipeline completes unattended ≥ 95% of nights; a failed run never replaces the last good bundle.
- Every published estimate has an interval, a placebo p-value, and a data-freshness stamp.
- On synthetic data with a known injected effect, each model recovers the effect within its 95% interval in ≥ 90% of simulations, and flags a null effect as significant in ≤ 7% of simulations.
- Lighthouse (mobile): Performance ≥ 90, Accessibility ≥ 95.
- Monthly cost ≤ $5 (see §10).

---

## 2. Users and use cases

| User | Need |
|------|------|
| Recruiters / clients viewing the portfolio | Understand within 10 seconds what the app shows and see that it is rigorous |
| Curious public (gamers, journalists) | "Did crime go up after GTA 6?" Get a straight, hedged answer with a picture |
| Technical reviewers | Inspect methodology, assumptions, placebo results, and the source code |

**Core questions the UI must answer, in order:**
1. Where are people playing most? (state exposure map)
2. Overall, did crime change? (headline number + verdict)
3. Where and for which crimes? (city and offense panels)
4. How sure are we, and how was this computed? (intervals, placebos, methodology)
5. What happened last time? (GTA V 2013)

---

## 3. Key timeline facts

| Item | Value |
|------|-------|
| GTA 6 launch (treatment date) | **2026-11-19** (post-period starts on this date, inclusive) |
| GTA V launch (historical analog) | **2013-09-17** |
| Thanksgiving 2026 / Black Friday | 2026-11-26 / 2026-11-27 |
| Christmas / New Year's Eve | 2026-12-25 / 2026-12-31 |
| Minimum post-period before any estimate is shown | 28 days of complete data (after the reporting-lag buffer) |
| Evaluation windows | 4, 8, 12 weeks post-launch (headline uses the longest available, capped at 12) |
| Reporting-lag buffer | Exclude the trailing N days per city (default 7, configurable) |

Because the launch is November 19, the earliest real estimate appears around **late December 2026**. Until then the app runs in `collecting` mode and shows baselines and GTA V results (§7.4).

---

## 4. Data

### 4.1 Sources

| Source | Granularity | Role | Notes |
|--------|-------------|------|-------|
| City open-data portals (Socrata, ArcGIS Hub, CKAN, Carto) | Incident-level, near-daily | **Primary signal** for city and national-pooled estimates | 15–25 cities that pass the freshness check (§4.3) |
| Real-Time Crime Index (AH Datalytics) | Monthly, hundreds of agencies | National monthly cross-check | Published with ~1-month lag; attribute per their terms |
| FBI Crime Data Explorer API | Annual / monthly, lagged ~1 yr | Historical baselines, population denominators, sanity checks | Requires api.data.gov key |
| Google Trends | Weekly / interest-by-region | **Exposure proxy**: state-level GTA 6 (and GTA V) search interest | Unofficial access is rate-limited, so cache aggressively; manual CSV fallback |
| US Census (PEP) | Annual | City and state population | For rates and weighting |

### 4.2 Offense taxonomy

All source offense codes map to these groups (mapping is versioned YAML per city):

| Group | Category | Model granularity |
|-------|----------|-------------------|
| `homicide` | Violent | Weekly (low counts) |
| `aggravated_assault` | Violent | Daily |
| `robbery` | Violent | Daily |
| `burglary` | Property | Daily |
| `larceny_theft` | Property | Daily |
| `motor_vehicle_theft` | Property | Daily |
| `violent_total` | Aggregate | Daily |
| `property_total` | Aggregate | Daily |

Rule: if a city × offense series averages < 5 incidents/day in the training window, model it weekly. Cities that cannot map an offense cleanly omit it; the gap is shown in the UI rather than filled.

### 4.3 City selection

Candidate cities (adapter type and dataset IDs **must be verified live**; portals change):
Chicago, New York City, Los Angeles, San Francisco, Seattle, Austin, Dallas, Denver, Philadelphia, Baltimore, Washington DC, Boston, New Orleans, Cincinnati, Kansas City MO, Detroit, Louisville, Nashville, Minneapolis, Oakland, Phoenix, Memphis, Raleigh, Tucson, Montgomery County MD.

A city is **included** only if all of the following hold:
1. Incident-level data with an occurrence date (not only report date) is available via a machine-readable API.
2. Data are updated at least weekly, and the latest occurrence date is ≤ 10 days old at verification time.
3. History goes back to at least 2021-07-01 (training window).
4. ≥ 4 of the 6 base offense groups can be mapped.

Cities with history back to **2011-01-01** are also eligible for the GTA V analysis.

Target: 15–25 included cities. The `verify-cities` command produces `pipeline/config/cities.verified.yaml`, which is committed.

### 4.4 Ingestion rules
- Pull **incremental** data nightly and **re-pull the trailing 60 days** every night, because police data are revised and late-filed.
- Deduplicate on `(city, source_incident_id, offense_group)`. If no ID exists, use a stable hash of the source row.
- Raw pulls are archived as compressed Parquet: `raw/{city}/{yyyy}/{mm}.parquet`.
- Postgres stores **daily aggregates** (`daily_counts`), not every incident. That keeps the small VPS fast. Raw Parquet is the replay source.
- Every ingest writes a `source_freshness` row: last occurrence date, rows pulled, status, error.

### 4.5 Exposure index (Google Trends)
- Query: topic "Grand Theft Auto VI" (fallback to search term "GTA 6"), interest by US state.
- Windows: (a) launch week through current; (b) the 8 weeks before launch (anticipation). Do the same for GTA V in 2013.
- Store the raw 0–100 values per state per window. Exposure for the difference-in-differences model is the **post-launch-week state interest, z-scored across states**.
- Each city inherits its state's exposure. DC is its own "state."
- Refresh weekly, not nightly. Trends data barely move day to day, and requests are rate-limited.

---

## 5. Analytics methodology

All models live in the Python pipeline and run nightly. Outputs are deterministic given inputs and a fixed seed.

### 5.1 Shared features
- Day-of-week effects; annual seasonality via Fourier terms (K=4, configurable).
- Holiday indicators: US federal holidays + Halloween, Black Friday, Christmas Eve, New Year's Eve, July 4 (and ±1 day windows where relevant).
- Pandemic-disruption indicator for 2020-03-01 → 2021-06-30. The training window starts 2021-07-01 by default, so it applies only to long-history runs such as GTA V.
- No weather variables.

### 5.2 Model A: BSTS counterfactual (headline)
- Per city × offense: structural time-series (local linear trend + weekly seasonality + Fourier annual + holiday regressors), fit on the pre-period, forecast the post-period.
- Implementation: `statsmodels` `UnobservedComponents` on log(1+count), with simulation-based prediction intervals transformed back to counts. TensorFlow is too heavy for the VPS.
- Output: daily observed, counterfactual mean, 95% interval; cumulative and average relative effect with 95% interval; posterior-style tail probability.

### 5.3 Model B: Interrupted time series (cross-check)
- Negative binomial GLM on counts with level-change and slope-change terms at the launch date plus the shared features.
- Output: level-change % with 95% CI; slope-change % per week with 95% CI.

### 5.4 Model C: Dose-response difference-in-differences
- Panel: city × day (or week) × offense, log(1+count).
- Specification: `y_ct = α_c + δ_t + β · (Post_t × Exposure_s(c)) + ε_ct`. City fixed effects absorb level differences; **date fixed effects absorb national shocks, including Thanksgiving and other holidays**.
- Standard errors clustered by state.
- Event-study variant: weekly leads and lags of exposure × week. The pre-launch leads test parallel trends, and the UI shows the pre-trend joint test p-value.
- Interpretation shown in the UI: "change in crime associated with one standard deviation higher state-level GTA 6 interest."

### 5.5 Placebo / backtest framework
- Re-run Model A for each city × offense on **placebo launch dates**: the same calendar date in 2022–2025, plus 20 random dates in the pre-period with enough lead and lag data.
- The placebo p-value is the share of placebo effects with |effect| ≥ |real effect|.
- Also report the empirical false-positive rate per model on the placebo set.

### 5.6 Pooling and verdicts
- **National (city-pooled):** random-effects meta-analysis (DerSimonian–Laird) of city-level Model A relative effects, per offense and for totals.
- **National (RTCI):** monthly Model A on RTCI national series, shown once ≥ 1 full post-launch month is published.
- **Multiple comparisons:** Benjamini–Hochberg across the city × offense grid; display q-values.
- **Verdict rule** (per estimate):
  - `increase`: 95% interval entirely > 0 **and** BH q < 0.05 **and** placebo p < 0.05
  - `decrease`: 95% interval entirely < 0 **and** BH q < 0.05 **and** placebo p < 0.05
  - `no_detectable_change`: otherwise
  - `insufficient_data`: series fails minimum-data checks
- **Methods-agreement badge:** "Methods agree" when A and B share the same sign and both intervals exclude 0, or both include 0. Otherwise "Methods disagree", which the UI shows prominently.

### 5.7 App states (gating)

| State | Condition | What the app shows |
|-------|-----------|--------------------|
| `pre_launch` | today < 2026-11-19 | Countdown, exposure map (anticipation window), baselines, GTA V results |
| `collecting` | post-launch complete days < 28 | Day counter "N of 28 days collected", observed-so-far vs counterfactual chart with an "early, not an estimate" label, no verdicts |
| `estimating` | ≥ 28 complete days | Full estimates, verdicts, summaries |

### 5.8 Language guardrails (UI copy and AI summaries)
- Say "estimated change", "associated with", "no detectable change". Never "caused", "proves", or "GTA 6 is making people commit crimes".
- Always show the interval next to the point estimate.
- Always show data freshness ("Data through Dec 21, 2026").

---

## 6. AI-generated summaries (OpenAI)

- **Provider:** OpenAI API only (env `OPENAI_API_KEY`). No Anthropic API in the product.
- **Model:** configured via env `OPENAI_MODEL`. Use a small, low-cost model and verify current model names at build time.
- **When:** in the nightly batch, after models finish. Never called from the web app or per visitor.
- **What:** 1–3 sentence plain-English summaries for (a) the national headline, (b) each city, (c) the GTA V page.
- **Input:** only the structured numeric results for that unit (JSON). No raw data, no free text from sources.
- **Output:** structured JSON `{ "summary": string }` via the API's structured-output / JSON-schema mode.
- **Caching:** key = SHA-256 of (prompt template version + model + input JSON). Regenerate only when the key changes. Cache is stored in Postgres (`ai_summaries`).
- **Grounding validator** (must pass, otherwise use the fallback):
  1. Every number in the summary appears in the input (after rounding normalization).
  2. No banned terms (`caused`, `causes`, `proves`, `because of GTA`, …) from a configurable list.
  3. The verdict wording matches the computed verdict.
  4. ≤ 60 words.
- **Fallback:** deterministic template text built from the same numbers. The site never shows an empty summary.
- **Budget guard:** track tokens per run in `ai_usage`. Hard cap via `OPENAI_MONTHLY_BUDGET_USD` (default `0.50`). If the cap is reached, use templates for the rest of the month. Also set a matching usage limit in the OpenAI dashboard.

---

## 7. Product / UX

Follow `DESIGN.md` exactly for tokens, type, radii, surfaces, and do's/don'ts. Use **Inter** as the font (SF Pro is not licensed for web use). No Apple marks, and no Rockstar / Take-Two / GTA logos, cover art, or trade dress. Use plain-text references to the game name only.

### 7.1 Information architecture

| Route | Purpose |
|-------|---------|
| `/` | Home: hero map → headline number → panels |
| `/city/[slug]` | One city: summary, offense grid, counterfactual charts, freshness |
| `/gta-v` | 2013 historical analysis using the same layout |
| `/methodology` | Methods, assumptions, placebo results, limitations, glossary |
| `/about` | Data sources and attribution, disclaimers, author, repo link |

### 7.2 Home page, top to bottom

1. **Global utility nav** (44px, Obsidian): wordmark text "GTA 6 Effect Tracker", links to Methodology, GTA V, About.
2. **Local section nav** (Graphite, 20px radius, sticky): product label + section links (Map · Headline · Cities · Offenses · Methods) + a Blue Purchase Pill styled CTA "Read the methodology".
3. **Hero stage: US map (Obsidian, full-bleed)**
   - State choropleth = GTA 6 search interest (exposure). Monochrome ramp from Steel `#333336` → Porcelain `#f5f5f7`.
   - City dots: area ∝ population; fill encodes verdict/effect on a **blue ↔ yellow diverging scale**: Electric Link `#2997ff` = decrease, Ash `#86868b` = no detectable change, Optical Yellow `#ffd500` = increase. Color is never the only cue: tooltip and table give the text verdict and number.
   - Product label above the map (32px/600): "GTA 6 Effect Tracker". Small Copper-New text marker "Updated <date>".
   - Hover/focus tooltip per city: name, verdict, effect %, interval. Clicking goes to `/city/[slug]`.
4. **Headline number** (directly below the map, still on Obsidian):
   - Display 80px/600 (96px on ≥1440px): e.g. "−1.2%". In `pre_launch`/`collecting` show "Day 9 of 28" instead.
   - Statement line: "Estimated change in reported crime across 21 US cities since GTA 6 launched."
   - Dark Pricing Capsule: "95% interval −3.8% to +1.5% · No detectable change".
   - AI or template summary in Ash body text.
   - Methods-agreement badge.
5. **Panels** (Carbon bands, 28px radii, no shadows):
   - Counterfactual chart: observed vs counterfactual band for the national pooled series, with a launch marker (Optical Yellow 1px line).
   - Offense grid: Feature Metric Tiles, one per offense group (effect %, interval, verdict).
   - Cities table / forest plot: sortable, with a city × effect forest plot. Cities with "Methods disagree" are flagged.
   - Exposure ↔ effect panel: Model C coefficient + event-study chart with the pre-trend p-value.
   - Placebo panel: histogram of placebo effects with the real effect marked.
   - GTA V teaser: a Pale Comparison Card linking to `/gta-v` ("What happened in 2013").
6. **Footer:** sources, last run time, "Not affiliated with Rockstar Games or Take-Two Interactive", repo link.

### 7.3 Accessibility
- All charts have a visually hidden data table or `aria-describedby` summary.
- Map is keyboard navigable (tab through city dots in descending population order). Provide a "View as table" toggle.
- Contrast: Ash `#86868b` text only at ≥ 14px on Obsidian/Carbon. Verify AA.
- Respect `prefers-reduced-motion` (no animated counters or map transitions).

### 7.4 Empty / degraded states
- `pre_launch` / `collecting`: as in §5.7. The GTA V card is promoted higher in the page.
- City stale (freshness > 14 days): grey out its dot, show a "Stale data" note, exclude it from pooling.
- Bundle fetch failure at build/revalidate: keep serving the last good static page (ISR behavior). Never render a blank page.

---

## 8. Architecture

```
                       ┌──────────────────────── Hetzner VPS (Docker Compose) ───────────────────────┐
City portals ─┐        │                                                                              │
RTCI ─────────┤        │  systemd timer (nightly 09:00 UTC)                                           │
FBI CDE ──────┼──────► │    └─ gta6fx run nightly                                                     │
Google Trends ┤        │         ingest → aggregate → features → models → placebo → pool             │
Census ───────┘        │         → summaries (OpenAI, cached) → publish bundle → revalidate webhook   │
                       │  Postgres 16  (daily_counts, freshness, results, ai_summaries, ai_usage)    │
                       │  /srv/raw/*.parquet   /srv/snapshots/{run_id}/*.parquet                      │
                       │  Caddy → https://data.<domain>/v1/  (static JSON, CORS, cache headers)      │
                       └──────────────────────────────────────────────────────────────────────────────┘
                                                         │ fetch (server-side, ISR + on-demand revalidate)
                                                         ▼
                                           Vercel (Next.js App Router, Hobby plan)
                                                         │ CDN-cached HTML
                                                         ▼
                                                      Visitors
GitHub Actions: lint + test on every PR; on main → build pipeline image → GHCR → SSH deploy to VPS.
Vercel Git integration deploys apps/web.
```

### 8.1 Components

| Component | Tech | Responsibility |
|-----------|------|----------------|
| `pipeline/` | Python 3.12, uv, pandas, statsmodels, SQLAlchemy 2 + Alembic, httpx, pydantic v2, pyarrow, openai SDK | All ingestion, modeling, summaries, publishing. CLI entry `gta6fx`. |
| `contracts/` | Pydantic models → JSON Schema → TypeScript types + Zod | Single source of truth for the results bundle |
| `apps/web/` | Next.js (App Router, TS), Tailwind v4 (DESIGN.md tokens), visx, d3-geo + us-atlas TopoJSON, Zod | Static/ISR site. Reads only published JSON. |
| `infra/` | Docker Compose, Caddy, systemd units, bash deploy scripts | VPS runtime |
| CI | GitHub Actions | Lint, type-check, tests, schema-sync check, deploy |

### 8.2 Data contract (published JSON)

Published under `https://data.<domain>/v1/` with an atomic swap: write to `runs/{run_id}/`, then update the `latest` symlink.

```
/v1/latest/bundle.json                    # ResultsBundle (small, < 300 KB)
/v1/latest/series/{scope}/{offense}.json  # scope = national | city slug
/v1/latest/gtav/bundle.json               # same schema, game = "GTAV"
/v1/latest/manifest.json                  # run metadata + source freshness
```

`ResultsBundle` (abridged; the pydantic model is authoritative):

```jsonc
{
  "schema_version": "1.0.0",
  "run_id": "2026-12-22T09:00:00Z-ab12cd",
  "generated_at": "...",
  "game": "GTA6",
  "launch_date": "2026-11-19",
  "status": "pre_launch | collecting | estimating",
  "days_post_launch": 33,
  "min_days_required": 28,
  "headline": {
    "scope": "national_pooled", "offense": "all_total",
    "effect_pct": -1.2, "ci_low": -3.8, "ci_high": 1.5,
    "verdict": "no_detectable_change", "placebo_p": 0.41, "q_value": 0.62,
    "methods_agree": true, "window_days": 26, "data_through": "2026-12-14",
    "summary": { "text": "...", "source": "ai | template" }
  },
  "exposure": [{ "state": "TX", "fips": "48", "interest_post": 74, "interest_pre": 61, "z": 0.8 }],
  "cities": [{
    "slug": "chicago", "name": "Chicago", "state": "IL", "lat": 41.88, "lon": -87.63,
    "population": 2664452, "data_through": "2026-12-14", "stale": false,
    "overall": { /* Effect */ }, "offenses": [{ "offense": "robbery", "effect": { /* Effect */ } }]
  }],
  "offenses": [{ "offense": "motor_vehicle_theft", "effect": { /* national pooled */ } }],
  "did": { "beta_pct_per_sd": 0.3, "ci_low": -0.9, "ci_high": 1.4, "pretrend_p": 0.55,
           "event_study": [{ "week": -4, "coef": 0.1, "low": -0.8, "high": 1.0 }] },
  "placebo": { "fpr_model_a": 0.06, "histogram": [{ "bin_low": -5, "bin_high": -4, "n": 3 }] },
  "rtci": { "available": false },
  "sources": [{ "name": "...", "url": "...", "attribution": "..." }]
}
```

Series files: `[{ "date", "observed", "cf_mean", "cf_low", "cf_high", "is_post", "is_lag_buffer" }]`.

### 8.3 Database (Postgres) core tables
- `cities` (slug PK, name, state, fips, lat, lon, population, adapter, dataset_ref, history_start, included bool)
- `offense_mappings` (city_slug, source_code, offense_group, mapping_version)
- `daily_counts` (city_slug, date, offense_group, count, ingested_at). PK (city_slug, date, offense_group)
- `source_freshness` (source, city_slug, last_occurrence_date, rows, status, error, checked_at)
- `rtci_monthly`, `fbi_annual`, `trends_state` (game, window, state, interest, fetched_at)
- `model_runs` (run_id, started_at, finished_at, status, git_sha, config_hash)
- `model_results` (run_id, game, scope, offense, model, payload jsonb)
- `ai_summaries` (cache_key PK, model, text, created_at), `ai_usage` (run_id, tokens_in, tokens_out, cost_usd)

Nightly backups: `pg_dump` compressed, keep 7 daily copies on the VPS. Raw Parquet is the disaster-recovery source.

### 8.4 Frontend data loading
- Server components fetch `bundle.json` with `next: { revalidate: 21600, tags: ["bundle"] }`.
- The pipeline calls `POST /api/revalidate` (secret header) after publishing → `revalidateTag("bundle")`.
- Every fetched payload is validated with the generated Zod schema. On failure: log, keep the last good page.
- `DATA_SOURCE=fixture` serves bundled fixture JSON (all three app states) for local dev, tests, and preview deployments.

---

## 9. Non-functional requirements

| Area | Requirement |
|------|-------------|
| Reliability | Pipeline steps are idempotent. A failed step aborts the run and leaves `latest` untouched. Failures are recorded in `model_runs`. |
| Runtime | Full nightly run < 45 min on the VPS. Placebo runs parallelized with `joblib` (n_jobs = vCPU count). |
| Reproducibility | `run_id`, git SHA, and config hash are stored with results. Seeds fixed. |
| Security | No secrets in repo. VPS: SSH keys only, ufw (22/80/443), unattended-upgrades, Postgres not exposed publicly. Revalidate endpoint protected by secret. |
| Observability | Structured JSON logs. `manifest.json` exposes freshness. Optional Healthchecks.io (free) ping at run end. |
| Privacy | Only aggregated counts are published. No incident-level data, addresses, or coordinates leave the VPS. |
| Politeness | Socrata app token, backoff on 429/5xx, ≤ 2 concurrent requests per host, `User-Agent` with contact URL. |
| Testing | Every module has tests. Unit tests never hit the network (recorded fixtures / respx). See CLAUDE.md. |

---

## 10. Budget (≤ $5/month)

| Item | Plan | Est. monthly |
|------|------|--------------|
| Hetzner VPS | Smallest shared-vCPU instance (verify current price; this is the dominant cost) | ~$4–5 |
| Vercel | Hobby (free; personal/non-commercial use) | $0 |
| GitHub Actions + GHCR | Public repo (free minutes and packages) | $0 |
| OpenAI | Small model, cached, ≤ ~40 summaries per changed run, hard cap $0.50 | < $0.20 typical |
| Domain / TLS | Subdomain of an existing domain; Caddy auto-TLS | $0 |
| **Total** | | **≤ $5** |

**Risk:** the VPS alone may land at or slightly above $5 after VAT/IPv4 fees. **Fallback architecture** (documented, not built in v1): run the pipeline in GitHub Actions on a nightly schedule, replace Postgres with DuckDB + Parquet committed to a data branch or Cloudflare R2 free tier, and publish JSON to R2. Pipeline code must keep storage behind a repository interface so this swap stays cheap.

---

## 11. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| A city portal changes schema or stops updating | Adapter contract tests with recorded fixtures; freshness check auto-excludes stale cities; verify-cities report |
| Google Trends blocks requests | Weekly cadence, caching, exponential backoff, manual CSV import path |
| Holiday season confounds the launch | Holiday regressors (A, B); date fixed effects (C); placebo dates on the same calendar date in prior years |
| Secular crime decline makes post-period look "down" | Trend components in A/B; DiD differencing; placebo distribution |
| Exposure correlates with demographics that also drive crime trends | Event-study pre-trend test shown in UI; framed as association |
| Many comparisons → false positives | BH correction, placebo p-values, conservative verdict rule |
| AI summary misstates results | Grounding validator + deterministic fallback |
| Users misread the result as causal proof | Copy guardrails (§5.8), methodology page, interval always visible |
| Trademark / IP | Text-only game references, no logos/art, non-affiliation disclaimer, Inter not SF Pro |

---

## 12. Milestones

| Milestone | Contents | PROMPTS.md |
|-----------|----------|------------|
| M1 Foundations | Repo, CI, contract, DB | 1–3 |
| M2 Data | City adapters, verification, aggregation, RTCI/FBI, Trends, calendar | 4–9 |
| M3 Models | ITS, BSTS, placebo/pooling/verdicts, DiD, GTA V | 10–14 |
| M4 Output | Summaries, orchestrator/publish | 15–16 |
| M5 Web | Design system + data layer, hero, panels and pages | 17–19 |
| M6 Ship | Infra, deploy, e2e, launch checklist | 20 |

---

## 13. Open questions (decide during build; defaults in brackets)
1. Final city list after verification [whatever passes §4.3, 15–25].
2. Trends topic vs. search term [topic, fallback term].
3. Domain for the data endpoint [subdomain of an existing domain].
4. Whether to add carjacking as a sub-offense where available [no for v1].
