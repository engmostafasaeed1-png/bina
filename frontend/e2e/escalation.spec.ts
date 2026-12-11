import { randomUUID } from "node:crypto";

import type { BrowserContext, Page } from "@playwright/test";

import { apiAs, expect, signInAs, test } from "./fixtures";

// The price escalation module (price_escalation) end to end over the real API: ali (contracts
// manager) sets up a Pn = a + b x (In / I0) formula over one index series, enters payment periods
// and reads the computed adjustment; vic (viewer) only reads. The tenant's licence must include
// price_escalation (see e2e/licence.ts).
//
// The figures: fixed portion a = 0.30, weight b = 0.70, contract SAR 10,000,000 completing on
// 2026-06-30, threshold 5% (only the part above it is adjusted), no lag. Index: 100 in the base
// month (2025-01) and 110 in 2025-03, so Pn(2025-03) = 0.30 + 0.70 x 1.10 = 1.07, a 7% move of
// which 2% is adjusted: SAR 1,000,000 x 0.02 = SAR 20,000. The forecast spreads the remaining
// SAR 9,000,000 over the 15 months April 2025 to June 2026 at the latest index (Pn 1.07):
// SAR 180,000, so SAR 200,000 can be claimed in all (a contractor project says "Claimable").

test.describe.configure({ mode: "serial" });

const TAG = randomUUID().slice(0, 8);
const SERIES = `E2E cement index ${TAG}`; // library series are tenant-wide, names unique

let ali: { context: BrowserContext; page: Page };
let projectId: string;
let seriesId: string;

const escalation = (tab: string) =>
  `/en/projects/${encodeURIComponent(projectId)}/escalation?tab=${tab}`;

/** The figures strip above the periods table. */
const figures = (page: Page) => page.getByRole("region", { name: "Escalation figures" });

/** As ali, on Results: adds a period row and saves the periods. */
async function addPeriod(page: Page, month: string, amount: string) {
  await page.getByRole("button", { name: "Add a period" }).click();
  const row = page.getByTestId("period-row").last();
  await row.getByLabel("Month", { exact: true }).fill(month);
  await row.getByLabel("Amount (SAR)").fill(amount);
  await page.getByRole("button", { name: "Save periods" }).click();
  await expect(page.getByText("Periods saved.")).toBeVisible();
}

test.beforeAll(async ({ browser }) => {
  ali = await signInAs(browser, "ali", "/en/projects");
});

test.afterAll(async () => {
  await ali?.context.close();
});

test("ali sets up the formula and sees the results wait for periods", async () => {
  const { page } = ali;
  const api = apiAs(page);
  const project = await api.post<{ id: string }>("/projects", {
    name: `Escalation tower ${TAG}`,
    code: `ESCAL-${TAG}`,
    contract_role: "contractor",
  });
  projectId = project.id;

  // The index library is shared by every project: one series with a base and a later value.
  const series = await api.post<{ id: string }>("/escalation/series", {
    name_en: SERIES,
    name_ar: `مؤشر الأسمنت ${TAG}`,
    country: "SA",
    source: "E2E synthetic series",
    unit: "index",
  });
  seriesId = series.id;
  await api.put(`/escalation/series/${seriesId}/values`, [
    { month: "2025-01-01", value: "100", status: "final" },
    { month: "2025-03-01", value: "110", status: "final" },
  ]);

  await page.goto(escalation("results"));
  await expect(page.getByText("Price escalation is not set up yet")).toBeVisible();

  await page.goto(escalation("setup"));
  await page.getByLabel("Contract value", { exact: true }).fill("10000000");
  await page.getByLabel("Completion date", { exact: true }).fill("2026-06-30");
  await page.getByLabel("Base month", { exact: true }).fill("2025-01");
  await page.getByLabel("Fixed portion (a)", { exact: true }).fill("0.30");
  await page.getByRole("button", { name: "Add an index" }).click();
  await page.getByLabel("Index series", { exact: true }).selectOption({ label: SERIES });

  // Fixed portion and weights must add up to exactly 1.0000: 0.30 alone does not.
  await page.getByLabel("Weight (b)", { exact: true }).fill("0.60");
  await expect(page.getByTestId("weights-sum")).toHaveAttribute("data-ok", "false");
  await page.getByLabel("Weight (b)", { exact: true }).fill("0.70");
  await expect(page.getByTestId("weights-sum")).toHaveAttribute("data-ok", "true");

  await page.getByLabel("Threshold (%)", { exact: true }).fill("5");
  await page.getByRole("button", { name: "Save setup" }).click();
  await expect(page.getByText("Setup saved.")).toBeVisible();

  await page.goto(escalation("results"));
  await expect(page.getByText("No payment periods yet.")).toBeVisible();
});

test("a payment period shows its Pn, the adjustment above the threshold and the forecast", async () => {
  const { page } = ali;
  await page.goto(escalation("results"));
  await addPeriod(page, "2025-03", "1000000");

  const row = page.getByTestId("period-2025-03");
  await expect(row).toContainText("SAR 1,000,000.00");
  await expect(row).toContainText("1.070000");
  await expect(row).toContainText("SAR 20,000.00"); // adjustment and cumulative

  const strip = figures(page);
  await expect(strip).toContainText("Cumulative adjustment");
  await expect(strip).toContainText("SAR 20,000.00");
  await expect(strip).toContainText("Forecast adjustment");
  await expect(strip).toContainText("SAR 180,000.00");
  await expect(strip).toContainText("Claimable");
  await expect(strip).toContainText("SAR 200,000.00");

  await expect(
    page.getByText("Months to completion").locator("xpath=following-sibling::dd"),
  ).toHaveText("15");
  await expect(
    page.getByText("Per month", { exact: true }).locator("xpath=following-sibling::dd"),
  ).toContainText("SAR 600,000.00");

  // The threshold warning: 7% against 5%.
  await expect(page.getByTestId("escalation-warning")).toContainText(
    /price factor Pn is 1\.070000: a move of 7% against the threshold of 5%/,
  );
});

test("a month without an index value is not available, never 0, until the value is added", async () => {
  const { page } = ali;
  await page.goto(escalation("results"));
  await addPeriod(page, "2025-04", "500000");

  const row = page.getByTestId("period-2025-04");
  await expect(row).toContainText("Not available");
  await expect(
    page.getByTestId("escalation-warning").filter({ hasText: "Index values are missing" }),
  ).toContainText(SERIES);
  await expect(figures(page)).toContainText("SAR 20,000.00"); // the cumulative is unchanged

  // April's index arrives (120): Pn = 0.30 + 0.70 x 1.20 = 1.14, 14% less the 5% threshold = 9%.
  await apiAs(page).put(`/escalation/series/${seriesId}/values`, [
    { month: "2025-04-01", value: "120", status: "final" },
  ]);
  await page.reload();
  const filled = page.getByTestId("period-2025-04");
  await expect(filled).toContainText("1.140000");
  await expect(filled).toContainText("SAR 45,000.00"); // 500,000 x 0.09
  await expect(filled).toContainText("SAR 65,000.00"); // cumulative: 20,000 + 45,000
  await expect(figures(page)).toContainText("SAR 65,000.00");
});

test("vic (viewer) reads the setup and results but cannot change them", async ({ browser }) => {
  test.setTimeout(120_000);
  const vic = await signInAs(browser, "vic", "/en/projects");
  const { page } = vic;
  try {
    await page.goto(escalation("results"));
    await expect(page.getByTestId("period-2025-03")).toContainText("SAR 20,000.00");
    await expect(page.getByRole("button", { name: "Save periods" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Add a period" })).toHaveCount(0);

    await page.goto(escalation("setup"));
    await expect(page.getByText("You can read the setup but not change it.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Save setup" })).toHaveCount(0);
  } finally {
    await vic.context.close();
  }
});
