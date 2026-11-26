import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/**
 * Full-stack e2e (Prompt 20): the site reading the pipeline's real published JSON through
 * Caddy (DATA_SOURCE=remote). The CI database is empty, so these checks are data-agnostic:
 * every route renders, validates, has no console errors, and meets the axe budget.
 */

function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(err.message));
  return errors;
}

for (const route of ["/", "/gta-v", "/methodology", "/about"]) {
  test(`${route} renders from published data`, async ({ page }) => {
    const errors = collectErrors(page);
    const res = await page.goto(route);
    expect(res?.status()).toBe(200);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("contentinfo")).toContainText("Not affiliated with Rockstar Games or Take-Two Interactive.");
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => v.id)).toEqual([]);
    expect(errors).toEqual([]);
  });
}

test("home shows map before the headline, with a data-through date", async ({ page }) => {
  await page.goto("/");
  const map = await page.locator("#map figure svg").boundingBox();
  const number = await page.getByTestId("headline-number").boundingBox();
  expect(map && number).toBeTruthy();
  expect(map!.y + map!.height).toBeLessThanOrEqual(number!.y);
  await expect(page.locator("#headline")).toContainText(/Data through [A-Z][a-z]{2} \d{1,2}, \d{4}/);
});

test("every included city page exists", async ({ page, request }) => {
  await page.goto("/");
  const slugs = await page.locator("#map a[data-slug]").evaluateAll((els) => els.map((e) => e.getAttribute("data-slug")));
  expect(slugs.length).toBeGreaterThan(0);
  for (const slug of slugs) {
    const res = await request.get(`/city/${slug}`);
    expect(res.status(), slug!).toBe(200);
  }
  expect((await request.get("/city/atlantis")).status()).toBe(404);
});

test("the footer reflects the published run", async ({ page }) => {
  await page.goto("/about");
  await expect(page.getByRole("contentinfo")).toContainText(/Last run [A-Z][a-z]{2} \d{1,2}, \d{4}, \d{2}:\d{2} UTC/);
});
