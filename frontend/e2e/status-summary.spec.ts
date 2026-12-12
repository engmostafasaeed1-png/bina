import { randomUUID } from "node:crypto";

import type { Browser, BrowserContext, Page } from "@playwright/test";

import { apiAs, expect, pmoFile, pmoManifest, signInAs, test, type PmoManifest } from "./fixtures";

// The AI status summary on a project's Overview, end to end over the real API and worker with
// the fake AI backend. The fake backend writes the summary from the figures it is given
// (`app.demo.scripted.status_summary_answer`), so the texts below are those words and the
// figures of the project: two P6 updates (the second finishes later) with the first made the
// baseline, so the project is late. ali (contracts manager) writes it; pat (project user) only
// reads. Needs the synthetic PMO set (e2e/pmo_fixtures.py, as pmo.spec.ts).

test.describe.configure({ mode: "serial" });

const TAG = randomUUID().slice(0, 8);
const IMPORT_ENDED = /^(Done|Failed|Waiting for the column mapping)$/;

let m: PmoManifest;
let ali: { context: BrowserContext; page: Page };
let pat: { context: BrowserContext; page: Page };
let projectId: string;

const overview = (id: string) => `/en/projects/${encodeURIComponent(id)}/overview`;

async function signIn(browser: Browser, who: "ali" | "pat") {
  return signInAs(browser, who, "/en/projects");
}

/** On the Imports tab: uploads one P6 export and waits until its import is done. */
async function importUpdate(page: Page, file: string) {
  await page.goto(`/en/projects/${encodeURIComponent(projectId)}/imports`);
  await expect(page.getByRole("heading", { name: "Import a file" })).toBeVisible();
  await page.getByLabel("What are you importing?").selectOption("p6_xer");
  await page.getByLabel("P6 export").setInputFiles(pmoFile(file));
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Uploaded." })).toBeVisible();
  await page.getByRole("link", { name: "Open the import" }).click();
  await expect(page).toHaveURL(/\/imports\/[0-9a-f-]{36}$/);
  await expect(page.getByTestId("import-status")).toHaveText(IMPORT_ENDED, { timeout: 120_000 });
  await expect(page.getByTestId("import-status")).toHaveText("Done");
}

test.beforeAll(async ({ browser }) => {
  m = pmoManifest();
  ali = await signIn(browser, "ali");
  pat = await signIn(browser, "pat");
});

test.afterAll(async () => {
  await ali?.context.close();
  await pat?.context.close();
});

test("a project with a late schedule is set up: two updates, the first the baseline", async () => {
  test.setTimeout(300_000);
  const { page } = ali;
  const project = await apiAs(page).post<{ id: string }>("/projects", {
    name: `Status tower ${TAG}`,
    code: `SS-${TAG}`,
    contract_role: "contractor",
  });
  projectId = project.id;

  await importUpdate(page, m.files.update1);
  await importUpdate(page, m.files.update2);

  await page.goto(`/en/projects/${encodeURIComponent(projectId)}/schedule`);
  const rows = page.getByTestId("update-row");
  await expect(rows).toHaveCount(2);
  const first = rows.first();
  await first.getByRole("button", { name: "Make baseline" }).click();
  await expect(first.getByTestId("baseline-badge")).toBeVisible();
});

test("a project user sees the summary section but cannot write one", async () => {
  const { page } = pat;
  await page.goto(overview(projectId));
  const section = page.getByTestId("status-summary");
  await expect(section.getByRole("heading", { name: "Status summaries" })).toBeVisible();
  await expect(section.getByText("No status summary has been written yet.")).toBeVisible();
  await expect(section.getByRole("button", { name: "Write status summary" })).toHaveCount(0);
});

test("ali writes a status summary and reads it: headline, figure lines and decisions", async () => {
  test.setTimeout(240_000);
  const { page } = ali;
  await page.goto(overview(projectId));
  const section = page.getByTestId("status-summary");
  await expect(section.getByText("No status summary has been written yet.")).toBeVisible();

  await section.getByRole("button", { name: "Write status summary" }).click();

  // The job runs in the worker: the row appears in the history and ends done, with the
  // headline label the figures give (the second update finishes after the baseline).
  const history = section.getByRole("list", { name: "Earlier summaries" });
  const row = history.getByRole("listitem").first();
  await expect(row.getByRole("button")).toBeVisible({ timeout: 120_000 });
  await expect(row).toContainText("Late");
  await expect(section.getByRole("button", { name: "Write status summary" })).toBeEnabled();

  await row.getByRole("button").click();
  const detail = section.getByTestId("status-summary-detail");
  await expect(detail).toBeVisible();
  await expect(detail.getByText("Needs review", { exact: true })).toHaveCount(0);

  // A section's English and Arabic texts, under its heading.
  const block = (heading: string) =>
    detail.getByRole("heading", { name: heading, exact: true }).locator("..");

  const overall = block("Overall");
  await expect(overall.locator("p[lang=en]")).toHaveText(
    "The project is late: the forecast finish is after the baseline.",
  );
  await expect(overall.locator("p[lang=ar]")).toHaveText(
    "المشروع متأخر: الانتهاء المتوقع بعد خط الأساس.",
  );

  // Figure lines with their labels, written from the schedule's figures.
  const schedule = block("Schedule and cost");
  await expect(schedule.locator("p[lang=en]")).toContainText(/Days late [1-9]\d*\./);
  await expect(schedule.locator("p[lang=ar]")).toContainText("أيام التأخير");
  const contract = block("Contract");
  await expect(contract.locator("p[lang=en]")).toContainText(
    "Overdue deadlines 0, Letters awaiting reply 0, Letters overdue 0.",
  );
  // No change records: the section is the fixed "not available" copy, whatever the model wrote.
  const changes = block("Changes");
  await expect(changes.locator("p[lang=en]")).toHaveText("Not available.");
  await expect(changes.locator("p[lang=ar]")).toHaveText("غير متاح.");

  // The decision points at the first reason for the status, labelled by that figure.
  const decisions = detail.getByRole("heading", { name: "Decisions to take" }).locator("..");
  await expect(decisions).toContainText("Figure: Reason for the status");
  await expect(decisions.locator("p[lang=en]")).toHaveText(
    "Decide how to address the first reason for this status.",
  );
  await expect(decisions.locator("p[lang=ar]")).toHaveText(
    "قرّر كيفية معالجة السبب الأول لهذه الحالة.",
  );

  // Where the figures come from.
  const freshness = detail.getByRole("heading", { name: "Where the figures come from" });
  await expect(freshness).toBeVisible();
  await expect(freshness.locator("..")).toContainText("P6 schedule (XER)");

  // Folding the open summary away leaves the history.
  await row.getByRole("button").click();
  await expect(detail).toHaveCount(0);
});

test("a second summary is added to the history, newest first, and the old one still opens", async () => {
  test.setTimeout(240_000);
  const { page } = ali;
  await page.goto(overview(projectId));
  const section = page.getByTestId("status-summary");
  const rows = section.getByRole("list", { name: "Earlier summaries" }).getByRole("listitem");
  await expect(rows).toHaveCount(1);

  await section.getByRole("button", { name: "Write status summary" }).click();
  await expect(rows).toHaveCount(2);
  await expect(rows.first().getByRole("button")).toBeVisible({ timeout: 120_000 });
  await expect(rows.first()).toContainText("Late");

  await rows.last().getByRole("button").click();
  await expect(section.getByTestId("status-summary-detail")).toContainText(
    "The project is late: the forecast finish is after the baseline.",
  );

  // The project user reads the same history.
  await pat.page.goto(overview(projectId));
  const patRows = pat.page
    .getByTestId("status-summary")
    .getByRole("list", { name: "Earlier summaries" })
    .getByRole("listitem");
  await expect(patRows).toHaveCount(2);
});
