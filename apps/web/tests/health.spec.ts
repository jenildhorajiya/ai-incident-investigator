import { expect, test } from "@playwright/test";

test("checks the running FastAPI service from the homepage", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "AI Incident Investigator" })).toBeVisible();
  await page.getByRole("button", { name: "Check backend health" }).click();
  await expect(page.getByRole("status")).toHaveText("Backend is healthy.");
});

test("shows failure and lets the user retry", async ({ page }) => {
  await page.route("**/api/healthz", (route) => route.fulfill({ status: 503 }), { times: 1 });
  await page.goto("/");
  const button = page.getByRole("button", { name: "Check backend health" });

  await button.click();
  await expect(page.getByRole("status")).toHaveText("Backend health check failed. Try again.");
  await button.click();
  await expect(page.getByRole("status")).toHaveText("Backend is healthy.");
});
