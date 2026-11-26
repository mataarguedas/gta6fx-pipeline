import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/**
 * Home hero (Prompt 18), run once per fixture state: each Playwright project serves a
 * build for one state (playwright.config.ts) and names it in `metadata.fixtureState`.
 */
const stateOf = () => test.info().project.metadata.fixtureState as "pre_launch" | "collecting" | "estimating";

const EXPECTED_NUMBER = { estimating: "−1.2%", collecting: "Day 11 of 28", pre_launch: "4 days" } as const;
const CITY_ORDER = ["new-york", "los-angeles", "chicago", "phoenix", "philadelphia"];

function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(err.message));
  return errors;
}

const dots = (page: Page) => page.locator("#map [data-layer=cities] a[data-slug]");

test("map appears before the headline number, in the DOM and on screen", async ({ page }) => {
  const errors = collectErrors(page);
  await page.goto("/");
  const map = page.locator("#map figure svg");
  const number = page.getByTestId("headline-number");
  await expect(map).toBeVisible();
  await expect(number).toHaveText(EXPECTED_NUMBER[stateOf()]);

  const nav = await page.getByRole("navigation", { name: /sections/ }).boundingBox();
  const mapBox = await map.boundingBox();
  const numBox = await number.boundingBox();
  expect(nav && mapBox && numBox).toBeTruthy();
  expect(nav!.y).toBeLessThan(mapBox!.y);
  expect(mapBox!.y + mapBox!.height).toBeLessThanOrEqual(numBox!.y);

  const order = await page.evaluate(() => {
    const m = document.querySelector("#map")!;
    const h = document.querySelector("#headline")!;
    return !!(m.compareDocumentPosition(h) & Node.DOCUMENT_POSITION_FOLLOWING);
  });
  expect(order).toBe(true);
  expect(errors).toEqual([]);
});

test("city dots are focusable in descending population order", async ({ page }) => {
  await page.goto("/");
  await expect(dots(page)).toHaveCount(10);
  await dots(page).first().focus();
  const focused: string[] = [];
  for (let i = 0; i < CITY_ORDER.length; i++) {
    focused.push((await page.evaluate(() => document.activeElement?.getAttribute("data-slug"))) ?? "");
    await page.keyboard.press("Tab");
  }
  expect(focused).toEqual(CITY_ORDER);
});

test("focusing a dot shows its tooltip; Escape hides it", async ({ page }) => {
  await page.goto("/");
  await dots(page).first().focus();
  const tip = page.getByRole("tooltip");
  await expect(tip).toBeVisible();
  await expect(tip).toContainText("New York City, NY");
  await expect(tip).toContainText(stateOf() === "estimating" ? "95% interval" : "Not yet estimated");
  await page.keyboard.press("Escape");
  await expect(tip).toBeHidden();
});

test("Enter on a dot navigates to the city page", async ({ page }) => {
  await page.goto("/");
  await page.locator('#map a[data-slug="chicago"]').focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/city\/chicago$/);
  await expect(page.getByRole("heading", { level: 1, name: "Chicago" })).toBeVisible();
});

test("View as table lists every city", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "View as table" }).click();
  const table = page.locator("#map").getByRole("table");
  await expect(table).toBeVisible();
  await expect(table.getByRole("row")).toHaveCount(11);
});

test("no serious or critical axe violations on /", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("headline-number")).toBeVisible();
  // Open the table too, so its markup is audited.
  await page.getByRole("button", { name: "View as table" }).click();
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`)).toEqual([]);
});

test("hero fits a 390px phone without horizontal scroll", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByTestId("headline-number")).toBeVisible();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});
