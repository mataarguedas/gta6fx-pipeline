import { expect, test } from "@playwright/test";

test("home page loads and shows the title", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });

  await page.goto("/");
  await expect(page).toHaveTitle(/GTA 6 Effect Tracker/);
  await expect(
    page.getByRole("heading", { level: 1, name: "GTA 6 Effect Tracker" }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});
