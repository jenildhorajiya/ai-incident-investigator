import { expect, test } from "@playwright/test";

test.use({ javaScriptEnabled: false });

test("publishes the case study and reproducible benchmark figures without the API", async ({ page }) => {
  await page.route("**/api/**", (route) => route.abort());
  await page.goto("/");
  const menu = page.getByRole("navigation", { name: "Main navigation" });
  await menu.getByRole("link", { name: "Engineering" }).click();
  await expect(page.getByRole("heading", { name: "Engineering the incident investigator" })).toBeVisible();
  await expect(page.getByText("57044bd0-3830-4c32-896e-6d2936ba52d4")).toBeVisible();
  await expect(page.getByRole("figure", { name: "Report completion" })).toContainText("5/6 · 83.3%");
  await expect(page.getByRole("figure", { name: "Correct root cause" })).toContainText("4/6 · 66.7%");
  await expect(page.getByRole("link", { name: "View CSV artifact" })).toHaveAttribute("href", /heldout-73-paid-v2\/results\.csv$/);
  await expect(page.getByRole("link", { name: "Evaluation and reproduction instructions" })).toHaveAttribute("href", /docs\/phase-6\.md$/);
  await expect(page.getByText("5/6 root-cause labels", { exact: true })).toBeVisible();
  await expect(page.getByText("4/6 evidence-supported conclusions", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Higher-limit run and reproduction" })).toHaveAttribute("href", /docs\/agent-quality\.md#temporary-output-limit-check$/);

  await menu.getByRole("link", { name: "Benchmarks" }).click();
  await expect(page.getByRole("figure", { name: "Correct root cause" })).toContainText("1/6 · 16.7%");
  await expect(page.getByRole("table", { name: "Original model comparison", exact: true })).toBeVisible();
  const followUp = page.getByRole("region", { name: "Revised LangGraph agent" });
  await expect(followUp).toContainText("6/6 reports completed · 6/6 correct root causes");
  await expect(followUp).toContainText("5/6 reports completed · 4/6 correct root causes");
  const higherLimit = followUp.locator(".recording-row").filter({ hasText: "Fresh workload rerun with a higher output limit" });
  await expect(higherLimit).toContainText("6/6 reports completed · 5/6 correct root causes");
  await expect(higherLimit).toContainText("4/6 evidence-supported conclusions · 5,200 output tokens per call");
  await expect(higherLimit.getByRole("link", { name: "View CSV artifact" })).toHaveAttribute("href", /heldout-107-agent-output-5200-v1\/results\.csv$/);
  await expect(page.getByRole("link", { name: "View JSON artifact" })).toHaveCount(6);
});
