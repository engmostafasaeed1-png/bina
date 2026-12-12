import { randomUUID } from "node:crypto";
import path from "node:path";

import type { BrowserContext, Page } from "@playwright/test";

import { apiAs, expect, signInAs, test, uniquePdf } from "./fixtures";

// The tenders module end to end, over the real API and worker with the fake AI backend (its
// tender_check and bid_analysis return one cited finding each: a "Fake gap" and a "Fake
// deviation"). Needs a licence with the `tender_analysis` module (see e2e/licence.ts).
//
// ali (contracts manager) creates the tender and runs the AI steps; pat (project user) only
// reads it.

test.describe.configure({ mode: "serial" });

const TAG = randomUUID().slice(0, 8);
const TENDER_TITLE = `Clinic fit-out tender ${TAG}`;
const SPEC_TITLE = `Tender specification ${TAG}`;
const LETTER_TITLE = `Al Noor covering letter ${TAG}`;
const BIDDER = `Al Noor Contracting ${TAG}`;
const PDF = path.resolve(__dirname, "../../backend/tests/fixtures/contract_en.pdf");
const csv = (name: string, text: string) => ({
  name,
  mimeType: "text/csv",
  buffer: Buffer.from(text, "utf8"),
});
const BOQ = csv(
  "boq.csv",
  "Item,Description,Unit,Qty\n1.1,Excavation in soft soil,m3,100\n1.2,Reinforced concrete,m3,50\n",
);
const PRICED = csv(
  "bid.csv",
  "Item,Description,Unit,Qty,Rate,Amount\n" +
    "1.1,Excavation in soft soil,m3,100,10,1000\n" +
    "1.2,Reinforced concrete,m3,50,20,1000\n",
);

let ali: { context: BrowserContext; page: Page };
let pat: { context: BrowserContext; page: Page };
let projectId: string;
let tenderUrl: string;

test.beforeAll(async ({ browser }) => {
  ali = await signInAs(browser, "ali", "/en/projects");
  pat = await signInAs(browser, "pat", "/en/projects");
});

test.afterAll(async () => {
  await ali?.context.close();
  await pat?.context.close();
});

test("ali creates a tender, attaches its document and runs the tender check", async () => {
  test.setTimeout(240_000);
  const { page } = ali;
  const api = apiAs(page);
  const project = await api.post<{ id: string }>("/projects", {
    name: `Tenders ${TAG}`,
    code: `TND-${TAG}`,
    contract_role: "contractor",
  });
  projectId = project.id;
  await api.upload("/documents", {
    file: uniquePdf(PDF, SPEC_TITLE),
    title: SPEC_TITLE,
    kind: "tender",
  });
  await api.upload("/documents", {
    file: uniquePdf(PDF, LETTER_TITLE),
    title: LETTER_TITLE,
    kind: "other",
  });

  await page.goto(`/en/projects/${encodeURIComponent(projectId)}/tenders`);
  await expect(page.getByRole("heading", { name: "No tenders yet" })).toBeVisible();
  await page.getByLabel("Title", { exact: true }).fill(TENDER_TITLE);
  await page.getByRole("button", { name: "Create tender" }).click();
  await expect(page).toHaveURL(/\/tenders\/[0-9a-f-]{36}$/);
  tenderUrl = page.url();
  await expect(page.getByRole("heading", { level: 1, name: TENDER_TITLE })).toBeVisible();

  // The check needs a document first.
  await expect(
    page.getByText("Attach the tender documents before running the check."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Run check" })).toBeDisabled();
  await page.getByLabel("Document", { exact: true }).selectOption({ label: SPEC_TITLE });
  await page.getByRole("button", { name: "Attach", exact: true }).click();
  await expect(
    page.getByRole("table", { name: "Documents attached to this tender" }),
  ).toContainText(SPEC_TITLE);

  await page.getByRole("button", { name: "Run check" }).click();
  // The worker reads the document with the fake AI: one cited gap.
  const finding = page.getByTestId("finding");
  await expect(finding).toHaveCount(1, { timeout: 120_000 });
  await expect(finding).toContainText("Fake gap");
  await expect(finding).toContainText("A fake finding for tests.");
  await expect(finding).toContainText("Medium");
  await expect(page.getByText(/^Last checked /)).toBeVisible();
});

test("ali imports the BOQ and a priced bid, then analyses the bid's letter", async () => {
  test.setTimeout(240_000);
  const { page } = ali;
  await page.goto(`${tenderUrl}?tab=boq`);
  await page.getByLabel("BOQ file").setInputFiles(BOQ);
  await page.getByRole("button", { name: "Import BOQ" }).click();
  await expect(page.getByTestId("boq-report")).toContainText("2 items imported");
  await expect(page.getByRole("table", { name: "BOQ items of this tender" })).toContainText(
    "Reinforced concrete",
  );

  await page.goto(`${tenderUrl}?tab=bids`);
  await page.getByLabel("Bidder name").fill(BIDDER);
  await page.getByRole("button", { name: "Add bidder" }).click();
  const upload = page.getByRole("region", { name: "Import a priced BOQ" });
  await upload.getByLabel("Priced BOQ file").setInputFiles(PRICED);
  await upload.getByLabel("Covering letter").selectOption({ label: LETTER_TITLE });
  await upload.getByRole("button", { name: "Import priced BOQ" }).click();
  await expect(page.getByTestId("bid-report")).toContainText("2 rows matched");
  await expect(page.getByTestId("bid-report")).toContainText("BOQ items left unpriced: 0");

  const analysis = page.getByRole("region", { name: "Bid analysis" });
  await expect(analysis).toContainText(BIDDER);
  await analysis.getByRole("button", { name: "Analyse bid" }).click();
  await expect(analysis.getByTestId("analysis-action")).toContainText(
    "Analysed. See the Findings tab.",
    { timeout: 120_000 },
  );

  // Both AI findings are on the Findings tab, each with the text it cites.
  await page.goto(`${tenderUrl}?tab=findings`);
  const titles = page.getByTestId("finding-title");
  await expect(titles.filter({ hasText: "Fake deviation" })).toHaveCount(1);
  await expect(titles.filter({ hasText: "Fake gap" })).toHaveCount(1);
});

test("pat, a project user, reads the tender but cannot create or run anything", async () => {
  const { page } = pat;
  await page.goto(`/en/projects/${encodeURIComponent(projectId)}/tenders`);
  await expect(page.getByRole("link", { name: TENDER_TITLE })).toBeVisible();
  await expect(page.getByRole("heading", { name: "New tender" })).toHaveCount(0);

  await page.goto(tenderUrl);
  await expect(page.getByRole("heading", { level: 1, name: TENDER_TITLE })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Tender check" })).toBeVisible();
  await expect(page.getByTestId("finding")).toContainText("Fake gap");
  await expect(page.getByRole("button", { name: "Run check" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Attach", exact: true })).toHaveCount(0);
});
