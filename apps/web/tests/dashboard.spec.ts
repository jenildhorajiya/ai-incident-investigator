import { expect, test } from "@playwright/test";

test("browses a recording, opens citations, and reviews benchmark figures offline", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/api/**", (route) => route.abort());
  await page.goto("/");
  await page.getByRole("link", { name: "Browse recordings" }).click();
  await expect(page.getByRole("heading", { name: "Recorded incidents" })).toBeVisible();
  await page.getByRole("link", { name: "Open recording" }).click();
  const report = page.getByRole("region", { name: "Investigation report" });
  await expect(report).toContainText("Payment-service authorization");
  await report.getByRole("link", { name: "payment-service · span" }).first().click();
  await expect(page.locator("article:target")).toContainText("POST /authorizations");
  await expect(page.locator("article:target")).toContainText("incident/traces.json");
  await expect(page.locator("article:target")).toContainText(/Trace [0-9a-f]{32}/);
  const metrics = page.getByRole("table", { name: "Recorded mean request duration in milliseconds" });
  await expect(page.getByText(/baseline window has insufficient Prometheus samples/)).toBeVisible();
  await expect(metrics.getByRole("row", { name: /payment-service/ })).toContainText("352.9");
  await page.getByText("View event timeline").click();
  await expect(page.getByRole("list", { name: "Event timeline" })).toContainText("finished");
  await page.getByRole("link", { name: "Benchmarks", exact: false }).first().click();
  const model = page.getByRole("table", { name: "Model comparison" });
  const agent = model.getByRole("row", { name: /LangGraph agent/ }).getByRole("cell");
  await expect(agent).toHaveText(["6", "0%", "0%", "100%", "20,728.53 ms", "$0.0092796"]);
  const rules = model.getByRole("row", { name: /Rules baseline/ }).getByRole("cell");
  await expect(rules).toHaveText(["6", "100%", "83.3%", "100%", "1.83 ms", "$0"]);
  await expect(page.getByRole("link", { name: "View JSON artifact" })).toHaveCount(2);
  expect(errors).toEqual([]);
});

test("shows live mode unavailable when the API has no private configuration", async ({ page }) => {
  test.skip(process.env.DASHBOARD_TEST_PRIVATE === "1", "Requires default backend");
  await page.goto("/investigate");
  await expect(page.getByText("Private live mode is disabled.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Start investigation" })).toHaveCount(0);
});

test("signs in, reconnects without duplicate progress, and shows restrictions and quota", async ({ page, request }) => {
  test.skip(process.env.DASHBOARD_TEST_PRIVATE !== "1", "Requires the PostgreSQL-backed test app");
  const denied = await request.post("/api/live/runs", {
    headers: { Origin: "http://127.0.0.1:3100" }, data: { question: "Unauthorized" },
  });
  expect(denied.status()).toBe(401);

  await page.goto("/investigate");
  await page.getByLabel("Account").fill(process.env.DASHBOARD_TEST_OWNER!);
  await page.getByLabel("Access token").fill(process.env.DASHBOARD_TEST_TOKEN!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByLabel("Question").fill("Test progress reconnect");
  await page.getByRole("button", { name: "Start investigation" }).click();
  await page.getByText("View event timeline").click();
  const timeline = page.getByRole("list", { name: "Event timeline" });
  await expect(timeline).toContainText("created");
  const reconnect = page.waitForRequest((req) => /\/events\?after=\d+$/.test(req.url()));
  await page.getByRole("button", { name: "Reconnect progress" }).click();
  await reconnect;
  await expect(page.getByRole("region", { name: "Investigation report" })).toContainText("Payment telemetry was observed.");
  await expect(timeline).toContainText("finished");
  const ids = await timeline.locator("[data-sequence]").evaluateAll((items) =>
    items.map((item) => Number((item as HTMLElement).dataset.sequence)));
  expect(ids).toEqual(ids.map((_, index) => index));
  expect(ids.length).toBeGreaterThan(2);
  await expect(page.getByText("Live trace identifiers and raw telemetry are restricted.")).toBeVisible();
  await expect(page.getByText("a".repeat(32), { exact: false })).toHaveCount(0);

  await page.getByLabel("Question").fill("Test worker failure");
  await page.getByRole("button", { name: "Start investigation" }).click();
  await expect(page.getByText("The worker stopped before it could complete the investigation.")).toBeVisible();
  await page.getByLabel("Question").fill("Exhausted quota");
  await page.getByRole("button", { name: "Start investigation" }).click();
  await expect(page.getByText("Daily investigation quota reached (UTC).", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Development sign-in" })).toBeVisible();
  await expect(page.getByText("Live trace identifiers", { exact: false })).toHaveCount(0);
});
