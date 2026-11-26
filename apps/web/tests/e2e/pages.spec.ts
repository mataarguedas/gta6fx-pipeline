import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/** Panels and secondary pages (Prompt 19), on the estimating fixture build. */

function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(err.message));
  return errors;
}

test("home → city → back", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/");
  const table = page.getByTestId("city-table");
  await table.scrollIntoViewIfNeeded();
  await table.getByRole("link", { name: "Los Angeles" }).click();
  await expect(page).toHaveURL(/\/city\/los-angeles$/);
  await expect(page.getByRole("heading", { level: 1, name: "Los Angeles" })).toBeVisible();
  await expect(page.locator("[data-chart=counterfactual] svg[role=img]").first()).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByTestId("headline-number")).toBeVisible();
  expect(errors).toEqual([]);
});

test("home panels render in order with charts", async ({ page }) => {
  await page.goto("/");
  const ids = ["map", "headline", "counterfactual", "offenses", "cities", "exposure", "placebo"];
  const ys: number[] = [];
  for (const id of ids) {
    const box = await page.locator(`#${id}`).boundingBox();
    expect(box, id).not.toBeNull();
    ys.push(box!.y);
  }
  expect(ys).toEqual([...ys].sort((a, b) => a - b));
  for (const chart of ["counterfactual", "forest", "event-study", "placebo"]) {
    await expect(page.locator(`[data-chart=${chart}] svg[role=img]`).first()).toBeVisible();
  }
});

test("city table sorts by clicking a header", async ({ page }) => {
  await page.goto("/");
  const table = page.getByTestId("city-table");
  const first = () => table.locator("tbody tr").first().getAttribute("data-slug");
  expect(await first()).toBe("austin");
  await table.getByRole("button", { name: /Estimate/ }).click();
  expect(await first()).toBe("los-angeles");
  await expect(table.getByRole("columnheader", { name: /Estimate/ })).toHaveAttribute("aria-sort", "ascending");
});

test("chart tooltip follows the pointer", async ({ page }) => {
  await page.goto("/");
  const svg = page.locator("#counterfactual [data-chart=counterfactual] svg[role=img]");
  await svg.scrollIntoViewIfNeeded();
  const box = (await svg.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.getByTestId("chart-tooltip")).toContainText("Observed");
});

test("/gta-v renders the 2013 analysis", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/gta-v");
  await expect(page.getByRole("heading", { level: 1, name: "What happened after GTA V (2013)" })).toBeVisible();
  await expect(page.getByTestId("headline-number")).toHaveText("+0.4%");
  await expect(page.getByTestId("launch-marker")).toContainText("GTA V launch");
  // Map dots jump to this page's city table, not to GTA 6 city pages.
  await page.locator('#map a[data-slug="chicago"]').focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/gta-v#gtav-city-chicago$/);
  expect(errors).toEqual([]);
});

test("/methodology anchors work", async ({ page }) => {
  await page.goto("/methodology");
  const toc = page.getByRole("navigation", { name: "On this page" });
  for (const [name, id] of [
    ["Verdict rule", "verdicts"],
    ["Glossary", "glossary"],
    ["Model C: dose-response difference-in-differences", "model-c"],
  ]) {
    await toc.getByRole("link", { name }).click();
    await expect(page).toHaveURL(new RegExp(`#${id}$`));
    await expect(page.locator(`#${id}`)).toBeInViewport();
  }
});

for (const route of ["/", "/city/chicago", "/city/denver", "/city/philadelphia", "/gta-v", "/methodology", "/about"]) {
  test(`axe: no serious or critical violations on ${route}`, async ({ page }) => {
    await page.goto(route);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
  });
}

test("charts measure their container on a phone (real-size labels, no overflow)", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const svg = page.locator("#counterfactual svg[role=img]");
  await svg.scrollIntoViewIfNeeded();
  await expect.poll(async () => Number(await svg.getAttribute("width"))).toBeLessThan(390);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
