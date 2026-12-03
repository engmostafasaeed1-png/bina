import { randomUUID } from "node:crypto";

import type { Browser, BrowserContext, Page } from "@playwright/test";

import {
  apiAs,
  expect,
  pmoFile,
  pmoManifest,
  signInAs,
  test,
  type PdfFile,
  type PmoManifest,
} from "./fixtures";

// The PMO data foundation end to end, over the real API and worker with the fake AI backend:
// the worker is e2e/notices_harness.py, whose scripted match returns the synthetic set's one
// AI pair. The files are the synthetic evaluation set (e2e/pmo_fixtures.py writes them into
// e2e/.pmo/; CI and backend-in-docker.sh run it), never real customer exports.
//
// ali (contracts manager) creates the projects and sets them up, pat (project user) imports and
// confirms links, vic (viewer) only reads. A second project, where we are the developer, shows
// the employer's cost words while the contractor project keeps its own.

test.describe.configure({ mode: "serial" });

const TAG = randomUUID().slice(0, 8);
const IMPORT_ENDED = /^(Done|Failed|Waiting for the column mapping)$/;

let m: PmoManifest;
let ali: { context: BrowserContext; page: Page };
let pat: { context: BrowserContext; page: Page };
let mainId: string;
let developerId: string;
let cji3: PdfFile;
let cji3ImportUrl: string;

/** A project tool's address; Links is a tab of Imports. */
const pmo = (projectId: string, tab: string, locale = "en") => {
  const path = tab === "links" ? "imports?tab=links" : tab;
  return `/${locale}/projects/${encodeURIComponent(projectId)}/${path}`;
};

/** As ali: a new project (the projects screen has no PMO fields, so through the API). */
async function createProject(page: Page, name: string): Promise<string> {
  const project = await apiAs(page).post<{ id: string }>("/projects", {
    name: `${name} ${TAG}`,
    code: `PMO-${TAG}-${name.slice(0, 3).toUpperCase()}`,
    // the contractor's side; "developer fit" switches the role on the Settings screen
    contract_role: "contractor",
  });
  return project.id;
}

/** As ali, on the Settings screen: currency, ERP system and (optionally) own organisation. */
async function saveSettings(
  page: Page,
  projectId: string,
  values: { currency: string; erpSystem: string; ownOrganisation?: string },
) {
  await page.goto(pmo(projectId, "settings"));
  await page.getByLabel("Project currency").fill(values.currency);
  if (values.ownOrganisation) {
    await page.getByLabel("Our organisation name").fill(values.ownOrganisation);
  }
  await page.getByLabel("ERP system").selectOption(values.erpSystem);
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Settings saved." })).toBeVisible();
}

type Upload = {
  source: "p6_xer" | "aconex" | "unifier" | "erp";
  files: Record<string, PdfFile>; // the file input's label -> the file
  fill?: (page: Page) => Promise<void>;
};

/** On the Imports tab: uploads the files, opens the import and returns its URL. */
async function upload(page: Page, projectId: string, u: Upload): Promise<string> {
  await page.goto(pmo(projectId, "imports"));
  await expect(page.getByRole("heading", { name: "Import a file" })).toBeVisible();
  await page.getByLabel("What are you importing?").selectOption(u.source);
  if (u.fill) await u.fill(page);
  for (const [label, file] of Object.entries(u.files)) {
    await page.getByLabel(label).setInputFiles(file);
  }
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Uploaded." })).toBeVisible();
  await page.getByRole("link", { name: "Open the import" }).click();
  await expect(page).toHaveURL(/\/imports\/[0-9a-f-]{36}$/);
  return page.url();
}

/**
 * On the import's page: waits for the import to end. When it stops at the column mapping,
 * `map` may change columns before the mapping is confirmed (a fresh tenant is asked for every
 * export type the first time). Expects it to end done.
 */
async function finishImport(page: Page, map?: (page: Page) => Promise<void>) {
  const status = page.getByTestId("import-status");
  await expect(status).toHaveText(IMPORT_ENDED, { timeout: 120_000 });
  if ((await status.textContent()) === "Waiting for the column mapping") {
    await expect(page.getByTestId("mapping-editor")).toBeVisible();
    if (map) await map(page);
    await page.getByRole("button", { name: "Confirm the mapping" }).click();
    await expect(status).toHaveText(IMPORT_ENDED, { timeout: 120_000 });
  } else {
    expect(map, "the import was expected to stop at the column mapping").toBeUndefined();
  }
  await expect(status, await page.locator("main").innerText()).toHaveText("Done");
}

async function signIn(browser: Browser, who: "ali" | "pat" | "vic") {
  return signInAs(browser, who, "/en/projects");
}

test.beforeAll(async ({ browser }) => {
  m = pmoManifest();
  // The amount column carries this run's mark, so the tenant's remembered mapping (an earlier
  // run's header) does not fit and the import stops at the mapping again.
  cji3 = pmoFile(m.files.cji3, { __RUN__: `e2e-${TAG}` });
  ali = await signIn(browser, "ali");
  pat = await signIn(browser, "pat");
});

test.afterAll(async () => {
  await ali?.context.close();
  await pat?.context.close();
});

test("ali creates a contractor project and sets currency, ERP and own organisation", async () => {
  const { page } = ali;
  mainId = await createProject(page, "Main tower");
  await saveSettings(page, mainId, {
    currency: "SAR",
    erpSystem: m.main.erp_system,
    ownOrganisation: m.main.own_organisation,
  });
  await expect(page.getByRole("radio", { name: "Contractor" })).toBeChecked();
});

test("pat imports two P6 updates; the schedule shows the delay and the critical path", async () => {
  test.setTimeout(300_000);
  const { page } = pat;
  for (const name of [m.files.update1, m.files.update2]) {
    await upload(page, mainId, { source: "p6_xer", files: { "P6 export": pmoFile(name) } });
    await finishImport(page);
  }

  await page.goto(pmo(mainId, "schedule"));
  const rows = page.getByTestId("update-row");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0).getByTestId("finish-change")).toHaveText("Not compared");
  await expect(rows.nth(1).getByTestId("finish-change")).toHaveText(
    `${m.finish_change_days} days later`,
  );
  await expect(page.getByTestId("critical-statement")).toContainText(
    "Critical path as scheduled by P6 in update 2",
  );
  await expect(page.getByTestId("critical-row").first()).toBeVisible();
});

test("pat imports the Aconex register and PDFs; a thread and its PDF open", async () => {
  test.setTimeout(240_000);
  const { page } = pat;
  await upload(page, mainId, {
    source: "aconex",
    files: {
      "Mail register (XLSX or CSV)": pmoFile(m.files.register),
      "Attachments (ZIP of PDFs)": pmoFile(m.files.attachments),
    },
  });
  await finishImport(page);

  await page.goto(pmo(mainId, "correspondence"));
  await expect(page.getByTestId("mail-row")).toHaveCount(m.mail_count);
  // the register's card (the first mail's thread beside it links mail numbers too)
  await page
    .getByTestId("mail-row")
    .filter({ hasText: `${m.mail.number} · ${m.mail.subject}` })
    .getByRole("link")
    .click();
  await expect(page).toHaveURL(/\/correspondence\/[0-9a-f-]{36}$/);
  await expect(page.getByText(m.mail.subject).first()).toBeVisible();
  const thread = page.getByTestId("thread-item");
  await expect(thread).toHaveCount(2);
  await expect(thread.filter({ hasText: m.mail.in_reply_to_subject })).toHaveCount(1);

  const attachments = page.getByTestId("mail-attachments");
  await expect(attachments).toContainText(m.mail.attachment);
  await attachments.getByRole("link").first().click();
  await expect(page).toHaveURL(/\/en\/documents\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});

test("pat imports the Unifier change orders", async () => {
  test.setTimeout(240_000);
  const { page } = pat;
  await upload(page, mainId, {
    source: "unifier",
    files: { "Records export (XLSX or CSV)": pmoFile(m.files.unifier) },
    fill: async (p) => {
      await p.getByLabel("Business process type").fill(m.bp_type);
      await p.getByLabel("Category").selectOption("change_order");
    },
  });
  await finishImport(page);
  await page.goto(pmo(mainId, "change-records"));
  await expect(page.getByTestId("change-row").first()).toBeVisible();
});

test("pat imports CJI3, maps the renamed column, and the same file again is refused", async () => {
  test.setTimeout(240_000);
  const { page } = pat;
  const cji3Upload: Upload = {
    source: "erp",
    files: { "ERP export (XLSX or CSV)": cji3 },
    fill: async (p) => {
      await p.getByLabel("Export type").selectOption("sap_cji3_actuals");
    },
  };
  cji3ImportUrl = await upload(page, mainId, cji3Upload);
  await finishImport(page, async (p) => {
    await p
      .locator("#map-amount_project")
      .selectOption(m.renamed_header.replace("__RUN__", `e2e-${TAG}`));
  });
  await expect(page.getByTestId("report-counts")).toContainText("Imported");

  await page.goto(pmo(mainId, "cost"));
  await expect(page.getByTestId("cost-row").first()).toBeVisible();
  await expect(page.getByTestId("totals-row")).toContainText(/\d/);

  // the same bytes again: refused at upload, with the way to the earlier import
  await page.goto(pmo(mainId, "imports"));
  await page.getByLabel("What are you importing?").selectOption("erp");
  await cji3Upload.fill!(page);
  await page.getByLabel("ERP export (XLSX or CSV)").setInputFiles(cji3);
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "This file was already imported into this project." }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: "Open the earlier import" })).toBeVisible();
});

test("links: rule and AI proposals, bulk-confirmed; earned value once a baseline is flagged", async () => {
  test.setTimeout(300_000);
  const { page } = pat;
  await page.goto(pmo(mainId, "links"));
  // the proposal job runs after each import; the AI step comes after the rules
  await expect(page.getByTestId("ai-badge")).toBeVisible({ timeout: 180_000 });
  const rows = page.getByTestId("link-row");
  await expect(rows.filter({ hasText: "Same code" }).first()).toBeVisible();
  await expect(rows.filter({ hasText: "Named in the record" }).first()).toBeVisible();
  const [activity, element] = m.ai_pair;
  const aiRow = rows.filter({ has: page.getByTestId("ai-badge") });
  await expect(aiRow).toHaveCount(1);
  await expect(aiRow).toContainText(activity);
  await expect(aiRow).toContainText(element);

  // every proposal fits on one page (50), so one "select all" confirms them all
  await expect(page.getByRole("button", { name: "Propose links again" })).toBeEnabled();
  const proposed = await rows.count();
  await page.getByRole("checkbox", { name: "Select all on this page" }).check();
  await expect(page.getByTestId("bulk-bar")).toContainText(`${proposed} selected`);
  await page.getByTestId("bulk-bar").getByRole("button", { name: "Confirm" }).click();
  await expect(page.getByTestId("bulk-result")).toHaveText(`${proposed} links confirmed.`);
  await expect(page.getByText("No links here.")).toBeVisible();
  await page.getByRole("tab", { name: "Confirmed" }).click();
  await expect(page.getByTestId("ai-badge")).toBeVisible();

  // earned value needs a baseline: none is flagged yet
  await page.goto(pmo(mainId, "cost"));
  await expect(page.getByTestId("ev-reason")).toHaveText(
    "Flag a baseline update to compute planned value.",
  );
  await page.goto(pmo(mainId, "schedule"));
  const first = page.getByTestId("update-row").first();
  await first.getByRole("button", { name: "Make baseline" }).click();
  await expect(first.getByTestId("baseline-badge")).toBeVisible();

  await page.goto(pmo(mainId, "cost"));
  const ev = page.getByTestId("earned-value");
  await expect(ev.getByTestId("ev-bac")).toBeVisible();
  for (const figure of ["ev-pv", "ev-ev", "ev-ac", "ev-spi", "ev-cpi"]) {
    await expect(ev.getByTestId(figure)).toContainText(/\d/);
  }
});

test("screenshots of Imports, Schedule, Correspondence, Cost and Links in EN and AR", async () => {
  test.setTimeout(180_000);
  const { page } = pat;
  const importPath = new URL(cji3ImportUrl).pathname.replace(/^\/en\//, "");
  for (const locale of ["en", "ar"] as const) {
    const shoot = (name: string) =>
      page.screenshot({ path: `e2e/screenshots/pmo-${name}-${locale}.png`, fullPage: true });
    await page.goto(`/${locale}/${importPath}`);
    await expect(page.getByTestId("import-status")).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("dir", locale === "ar" ? "rtl" : "ltr");
    await shoot("imports");
    await page.goto(pmo(mainId, "schedule", locale));
    await expect(page.getByTestId("critical-row").first()).toBeVisible();
    await shoot("schedule");
    await page.goto(pmo(mainId, "correspondence", locale));
    await expect(page.getByTestId("mail-row").first()).toBeVisible();
    await shoot("correspondence");
    await page.goto(pmo(mainId, "cost", locale));
    await expect(page.getByTestId("cost-row").first()).toBeVisible();
    await expect(page.getByTestId("ev-bac")).toBeVisible();
    await shoot("cost");
    await page.goto(pmo(mainId, "links", locale));
    await page.getByRole("tab").nth(1).click(); // Confirmed (after Proposed), in either language
    await expect(page.getByTestId("link-row").first()).toBeVisible();
    await shoot("links");
  }
});

test("vic (viewer) sees every screen but Cost, and no upload or confirm button", async ({
  browser,
}) => {
  test.setTimeout(180_000);
  const vic = await signIn(browser, "vic");
  const { page } = vic;
  try {
    await page.goto(pmo(mainId, "imports"));
    await expect(page.getByTestId("import-row").first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Import a file" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Import", exact: true })).toHaveCount(0);

    await page.goto(cji3ImportUrl);
    await expect(page.getByTestId("import-status")).toHaveText("Done");

    await page.goto(pmo(mainId, "schedule"));
    await expect(page.getByTestId("update-row")).toHaveCount(2);
    await expect(page.getByRole("button", { name: /baseline/i })).toHaveCount(0);

    await page.goto(pmo(mainId, "correspondence"));
    await expect(page.getByTestId("mail-row")).toHaveCount(m.mail_count);

    await page.goto(pmo(mainId, "change-records"));
    await expect(page.getByTestId("change-row").first()).toBeVisible();

    // cost is not shown to a viewer: the no-permission notice, no figures
    await page.goto(pmo(mainId, "cost"));
    await expect(
      page.getByRole("alert").filter({ hasText: "You don't have permission to do this." }),
    ).toBeVisible();
    await expect(page.getByTestId("cost-row")).toHaveCount(0);
    await expect(page.getByTestId("earned-value")).toHaveCount(0);

    // ...but keeps the schedule figures: SPI on the Overview's banner, with no CPI beside it
    await page.goto(pmo(mainId, "overview"));
    const banner = page.getByRole("heading", { level: 1 }).locator("xpath=ancestor::section[1]");
    await expect(banner.getByText("Schedule (SPI)")).toBeVisible();
    await expect(banner.getByText("Cost (CPI)")).toHaveCount(0);
    await expect(page.locator('a[href*="/cost"]')).toHaveCount(0);

    await page.goto(pmo(mainId, "links"));
    await expect(page.getByRole("tablist").first()).toBeVisible();
    await page.getByRole("tab", { name: "Confirmed" }).click();
    await expect(page.getByTestId("link-row").first()).toBeVisible();
    await expect(page.getByRole("checkbox")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Confirm" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Propose links again" })).toHaveCount(0);

    await page.goto(pmo(mainId, "settings"));
    await expect(page.getByText("You can view these settings but not change them.")).toBeVisible();
    await expect(page.getByTestId("contract-role")).toHaveText("Contractor");
    await expect(page.getByRole("button", { name: /^Save/ })).toHaveCount(0);
  } finally {
    await vic.context.close();
  }
});

test("developer fit: an employer project shows the employer's cost words", async () => {
  test.setTimeout(240_000);
  developerId = await createProject(ali.page, "Employer villas");
  const a = ali.page;
  await a.goto(pmo(developerId, "settings"));
  await a.getByRole("radio", { name: "Developer (employer)" }).check();
  await a.getByRole("button", { name: "Save role" }).click();
  await expect(a.getByRole("status").filter({ hasText: "Role saved." })).toBeVisible();
  await saveSettings(a, developerId, { currency: "SAR", erpSystem: m.developer.erp_system });
  await a.goto(pmo(developerId, "overview"));
  // the Overview's hero: the project's name as the page's h1, with our role as its pill
  const title = a.getByRole("heading", { level: 1, name: `Employer villas ${TAG}` });
  await expect(title).toBeVisible();
  const hero = a.locator("section").filter({ has: title }).last();
  await expect(hero.getByText("Developer", { exact: true })).toBeVisible();
  await expect(hero).toContainText("Developer (employer)");

  const { page } = pat;
  await upload(page, developerId, {
    source: "erp",
    files: { "ERP export (XLSX or CSV)": pmoFile(m.files.fusion) },
    fill: async (p) => {
      await p.getByLabel("Export type").selectOption("fusion_actuals");
    },
  });
  await finishImport(page);

  await page.goto(pmo(developerId, "cost"));
  await expect(page.getByTestId("cost-row").first()).toBeVisible();
  for (const name of ["Committed (contracts awarded)", "Contractor and consultant invoices"]) {
    await expect(page.getByRole("columnheader", { name, exact: true })).toBeVisible();
  }

  // the contractor project keeps the contractor's words
  await page.goto(pmo(mainId, "cost"));
  await expect(page.getByTestId("cost-row").first()).toBeVisible();
  for (const name of ["Committed", "Supplier invoiced"]) {
    await expect(page.getByRole("columnheader", { name, exact: true })).toBeVisible();
  }
  await expect(
    page.getByRole("columnheader", { name: "Committed (contracts awarded)" }),
  ).toHaveCount(0);
});
