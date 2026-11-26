# Launch checklist

Prompt 20's launch gate. A box is ticked only when it has been verified **in production**;
the notes say what has been verified so far and where. Last updated 2026-11-26.

- [ ] **VPS bootstrapped; first real nightly run succeeded; `latest` populated**
  - Not started: no server has been ordered (see the budget item).
  - Verified locally and in CI: the image builds, `deploy.sh` migrates, `nightly.sh` publishes a
    contract-valid tree, Caddy serves it, `backup.sh` writes and prunes, `rollback.sh` swaps
    `latest` (`infra/tests/stack_test.sh`). Bootstrap itself has only been linted
    (shellcheck); its first real run is on the server.
- [ ] **Revalidation webhook updates the live site within a minute of publish**
  - Endpoint and secret check covered by tests (`apps/web/tests/unit/revalidate-route.test.ts`,
    `pipeline/tests/unit/test_publish.py`). Needs the production URL and matching secrets.
- [ ] **OpenAI usage limit set in the dashboard to match `OPENAI_MONTHLY_BUDGET_USD`**
  - Owner action in the OpenAI dashboard. The code-side cap (default $0.50) is in place.
- [ ] **Healthcheck ping configured** (optional)
  - Create a free Healthchecks.io check (daily, 09:00 UTC, grace about 1 hour) and set
    `HEALTHCHECK_URL` in `/srv/gta6fx/.env`.
- [ ] **Monthly cost confirmed ≤ $5 in [budget.md](budget.md)**
  - **Blocked.** On 2026-11-26 Hetzner's plans were unavailable to order and tracked prices put
    the smallest suitable plan at ≈ $6.30–7.50/month before VAT. Choose an option in budget.md.
- [ ] **Non-affiliation disclaimer, sources, and attribution visible**
  - Verified on the fixture builds and the full-stack build (footer disclaimer and sources on
    every route, attribution on /about; Playwright `smoke`, `pages`, `remote` specs). Re-check
    on the production URL.
- [ ] **Lighthouse and axe budgets pass on production**
  - Pass on the fixture build (Lighthouse mobile: performance and accessibility 100 on /,
    /city/chicago, /gta-v, /methodology; axe: no serious or critical findings on every route) and
    axe passes on the full-stack build. Run against production after launch:
    `pnpm -C apps/web exec lhci collect --url=https://<site>/ && pnpm -C apps/web exec lhci assert`.
- [ ] **README updated with live URL, screenshots, architecture diagram, and methodology link**
  - Screenshots, architecture diagram, and methodology link are in the README; the live URL
    is a placeholder until launch.
