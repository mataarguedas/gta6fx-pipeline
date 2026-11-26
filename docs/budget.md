# Budget

Target (PRD §1.1 G6, CLAUDE.md §1 rule 4): **≤ US$5/month total.**

## Status: not confirmed (checked 2026-11-26)

The PRD flagged the VPS as the dominant cost and a risk. The live check on 2026-11-26 found:

- **hetzner.com/cloud** (Cost-Optimized: CX23, CAX11, …; Regular Performance: CPX…): every plan
  was marked **“This product is currently unavailable. Please check back later.”** The price
  fields are filled in by the browser and were empty in the page text, so no first-party price
  could be read.
- **Third-party price trackers (November 2026)** put the smallest suitable plans at about
  **€5.49–5.99/month for CX23** (2 vCPU, 4 GB, x86) and **€5.99–6.49/month for CAX11**
  (2 vCPU, 4 GB, Arm), with a primary IPv4 at €0.50/month where it is not included, after
  Hetzner's 2026 price rises. That is roughly **US$6.30–7.50/month before VAT** (at about
  1.15 USD/EUR; check the day's rate), and VAT may apply depending on your billing country.

So the PRD's primary architecture, on Hetzner, no longer fits ≤ $5. Nothing has been ordered.

| Item | Plan | Monthly |
|------|------|---------|
| VPS | Smallest 2 vCPU / 4 GB plan (Hetzner CX23/CAX11, when orderable) | **≈ $6.30–7.50 + VAT** |
| Vercel | Hobby (free; personal, non-commercial) | $0 |
| GitHub Actions + GHCR | Public repo (free minutes and public packages) | $0 |
| OpenAI | Small model, cached, hard cap `OPENAI_MONTHLY_BUDGET_USD=0.50` | < $0.20 typical, $0.50 max |
| Domain / TLS | Subdomain of an existing domain; Caddy + Let's Encrypt | $0 |
| Healthchecks.io | Free tier (optional) | $0 |
| **Total** | | **≈ $6.50–8.00 + VAT: over budget** |

## Options

1. **Accept the overage** and run the PRD architecture on the smallest VPS when it is
   orderable (≈ $1.50–3/month over). Nothing in the repo changes.
2. **A different VPS provider** with a plan at ≤ $4.50/month that has at least 2 GB RAM (the
   nightly models need it). The infra is provider-agnostic (any Ubuntu 24.04 / Debian 12
   server); verify specs, IPv4 pricing, and VAT on the day.
3. **The PRD §10 fallback (≈ $0.20/month, OpenAI only)**: run the pipeline in GitHub Actions on
   a nightly schedule, store data as DuckDB/Parquet, and publish the JSON tree to Cloudflare R2's
   free tier (10 GB storage, free egress) behind a custom domain. Cost-wise this is the only
   option that clearly meets the target. It is not built in v1. Steps to switch:
   1. Add DuckDB implementations of the repository Protocols in `pipeline/src/gta6fx/db/`
      (the in-memory implementations already pass the shared repo test suite, which the
      DuckDB ones must also pass).
   2. Persist the DuckDB file and raw Parquet between runs: an R2 bucket (S3 API) or a data
      branch. Download at the start of the job, upload at the end.
   3. Add a publisher that uploads `runs/{run_id}/` and then rewrites `latest/` objects (R2 has
      no symlinks; upload the new run first, then copy it to `latest/` so readers never see a
      partial run), and keeps 7 runs.
   4. A scheduled workflow (`cron: "0 9 * * *"`) that runs `gta6fx run nightly` with the secrets
      from GitHub Actions secrets, then calls the revalidate webhook.
   5. Point Vercel's `DATA_BASE_URL` at the R2 custom domain; set CORS on the bucket to the same
      origins as `CORS_ORIGIN_REGEX`.
   6. Retire the VPS (`infra/` stays usable for anyone who prefers it).

   Watch the Actions limits: public repos get free standard runners, a job may run up to
   6 hours, and the nightly run is < 45 minutes (PRD §9).

## Guardrails that stay in place either way

- OpenAI spend is capped in code (`OPENAI_MONTHLY_BUDGET_USD`, default $0.50, month-to-date
  from `ai_usage`); set the same limit in the OpenAI dashboard as a second stop.
- No managed database, no paid Vercel features, no paid monitoring.
- Container logs are capped (10 MB × 3 per container) and backups keep 7 days, so disk use is
  bounded on the smallest plans.

When a provider and plan are chosen, record the plan name, the price seen on the provider's
own page, and the date here, and tick the budget line in
[launch-checklist.md](launch-checklist.md).
