import { expect, test } from "@playwright/test";

const ROUTES = ["/", "/city/chicago", "/gta-v", "/methodology", "/about"];

for (const route of ROUTES) {
  test(`${route} renders the shell with no console errors`, async ({ page }) => {
    const errors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") errors.push(msg.text());
    });
    page.on("pageerror", (err) => errors.push(err.message));

    const res = await page.goto(route);
    expect(res?.status()).toBe(200);
    await expect(page).toHaveTitle(/GTA 6 Effect Tracker/);
    await expect(page.getByRole("navigation", { name: "Global" })).toBeVisible();
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const footer = page.getByRole("contentinfo");
    await expect(footer).toContainText("Not affiliated with Rockstar Games or Take-Two Interactive.");
    await expect(footer.getByRole("link", { name: "Source code" })).toBeVisible();
    expect(errors).toEqual([]);
  });
}

test("home shows the product title and the sticky local nav", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "GTA 6 Effect Tracker" })).toBeVisible();
  const cta = page.getByRole("link", { name: "Read the methodology" });
  await expect(cta).toBeVisible();
  await cta.click();
  await expect(page).toHaveURL(/\/methodology$/);
});

test("global nav links navigate", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("navigation", { name: "Global" }).getByRole("link", { name: "GTA V" }).click();
  await expect(page).toHaveURL(/\/gta-v$/);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("GTA V");
});

test("unknown city is a 404", async ({ page }) => {
  const res = await page.goto("/city/atlantis");
  expect(res?.status()).toBe(404);
});

test("revalidate endpoint rejects requests without the secret", async ({ request }) => {
  const res = await request.post("/api/revalidate", { data: { tag: "bundle" } });
  expect(res.status()).toBe(401);
});
