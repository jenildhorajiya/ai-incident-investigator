import { expect, test } from "@playwright/test";

test.use({ javaScriptEnabled: false });

test("publishes the case study and reproducible benchmark figures without the API", async ({ page }) => {
  await page.route("**/api/**", (route) => route.abort());
  await page.goto("/");
  const menu = page.getByRole("navigation", { name: "Main navigation" });
  await menu.getByRole("link", { name: "Engineering" }).click();
  await expect(page.getByRole("heading", { name: "Engineering the incident investigator" })).toBeVisible();
  const completion = page.getByRole("figure", { name: "Report completion" });
  const accuracy = page.getByRole("figure", { name: "Correct root cause" });
  await expect(completion.getByRole("listitem").filter({ hasText: "LangGraph agent · seed 107" })).toContainText("6/6 · 100%");
  await expect(accuracy.getByRole("listitem").filter({ hasText: "LangGraph agent · seed 107" })).toContainText("5/6 · 83.3%");
  await expect(page.getByText("4/6 evidence-supported conclusions", { exact: true })).toBeVisible();
  await expect(page.getByText("5/6 evidence-supported conclusions", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Evaluation and reproduction instructions" })).toHaveAttribute("href", /docs\/phase-6\.md$/);
  await expect(page.getByRole("link", { name: "Higher-limit run and reproduction" })).toHaveAttribute("href", /docs\/agent-quality\.md#temporary-output-limit-check$/);
  await expect(page.getByRole("link", { name: "Original model comparison" })).toHaveAttribute("href", "/benchmarks#original-model-comparison");

  await menu.getByRole("link", { name: "Benchmarks" }).click();
  const latest = page.getByRole("region", { name: "Model comparison", exact: true });
  const original = page.getByRole("region", { name: "Original model comparison", exact: true });
  await expect(latest.locator('a[href$="heldout-107-agent-output-5200-v1/results.csv"]')).toBeVisible();
  await expect(original.locator('a[href$="heldout-73-agent-paired-v2/results.csv"]')).toBeVisible();
  await expect(page.getByRole("heading", { name: "Revised LangGraph agent" })).toHaveCount(0);
});
