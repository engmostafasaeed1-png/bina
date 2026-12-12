import { randomUUID } from "node:crypto";

import type { BrowserContext, Page } from "@playwright/test";

import { apiAs, expect, signInAs, test } from "./fixtures";

// The off-plan escrow tracker (module offplan_escrow) end to end over the real API: ali (contracts
// manager) sets up the escrow account of a developer project, adds a certificate and prepares a
// draw whose suggested amount is worked out from the stage's release share; vic (viewer) only
// reads. The tenant's licence must include offplan_escrow (see e2e/licence.ts).

test.describe.configure({ mode: "serial" });

const TAG = randomUUID().slice(0, 8);
const FOUNDATIONS = `Foundations ${TAG}`;
const STRUCTURE = `Structure ${TAG}`;

let ali: { context: BrowserContext; page: Page };
let projectId: string;

/** A tab of the project's escrow screen. */
const escrow = (tab: string) => `/en/projects/${encodeURIComponent(projectId)}/escrow?tab=${tab}`;

test.beforeAll(async ({ browser }) => {
  ali = await signInAs(browser, "ali", "/en/projects");
});

test.afterAll(async () => {
  await ali?.context.close();
});

test("ali saves the escrow account and refuses a full IBAN", async () => {
  const { page } = ali;
  // Escrow is for the developer's own projects: the employer side.
  const project = await apiAs(page).post<{ id: string }>("/projects", {
    name: `Escrow tower ${TAG}`,
    code: `ESC-${TAG}`,
    contract_role: "employer",
  });
  projectId = project.id;

  await page.goto(escrow("overview"));
  await expect(page.getByText("Set up the escrow account first")).toBeVisible();

  await page.goto(escrow("setup"));
  await expect(page.getByText("Save the account first")).toBeVisible();
  await page.getByLabel("Wafi licence number").fill(`WAFI-${TAG}`);
  await page.getByLabel("Bank", { exact: true }).fill("Riyad Bank");

  // Only the last 4 digits are kept: a longer number is refused at once, never saved.
  await page.getByLabel("Account, last 4 digits").fill("123456");
  await expect(page.getByText("Enter exactly 4 digits: the last 4 of the account.")).toBeVisible();
  await page.getByLabel("Account, last 4 digits").fill("4321");
  await expect(page.getByText("Enter exactly 4 digits")).toHaveCount(0);

  await page.getByLabel("Total sellable value (SAR, optional)").fill("10000000");
  await page.getByRole("button", { name: "Save account" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Account saved." })).toBeVisible();

  // The stages come from the licence; the API sets them (the editor is covered by unit tests).
  await apiAs(page).put(`/projects/${projectId}/escrow/stages`, [
    {
      name: FOUNDATIONS,
      threshold_pct: "30",
      release_kind: "cumulative_share",
      release_share_pct: "20",
    },
    {
      name: STRUCTURE,
      threshold_pct: "60",
      release_kind: "cumulative_share",
      release_share_pct: "50",
    },
  ]);

  await page.goto(escrow("setup"));
  await expect(page.getByLabel("Wafi licence number")).toHaveValue(`WAFI-${TAG}`);
  await expect(page.getByLabel("Account, last 4 digits")).toHaveValue("4321");
});

test("a certificate past the threshold raises the draw-ready warning and a draw is suggested", async () => {
  const { page } = ali;
  await page.goto(escrow("setup"));
  await page.getByLabel("Issued on").fill("2026-11-15");
  await page.getByLabel("Issued by").fill("Consultant Dar");
  await page.getByLabel("Certified %", { exact: true }).fill("35");
  await page.getByRole("button", { name: "Add certificate" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Certificate added." })).toBeVisible();

  // 35% certified is past the first stage's 30% threshold and short of the second's 60%.
  await page.goto(escrow("overview"));
  const warnings = page.getByTestId("escrow-warning");
  await expect(warnings).toHaveCount(1);
  await expect(warnings.first()).toContainText(
    `${FOUNDATIONS} is certified at 35% (threshold 30%) and has no draw yet.`,
  );

  // The warning's link opens the new-draw form on that stage.
  await warnings.first().getByRole("link", { name: "Prepare draw" }).click();
  await expect(page.getByLabel("Stage", { exact: true })).toHaveValue(/.+/);
  await expect(page.getByLabel("Stage", { exact: true }).locator("option:checked")).toHaveText(
    FOUNDATIONS,
  );
  await page.getByLabel("Collected to date (SAR)").fill("2000000");
  await page.getByRole("button", { name: "Create draft" }).click();

  // 20% of SAR 2,000,000 collected, nothing released before: SAR 400,000.
  await expect(page.getByRole("heading", { name: `Draw: ${FOUNDATIONS}` })).toBeVisible();
  await expect(
    page.getByText(/20% × SAR 2,000,000 .* SAR 0 released before = SAR 400,000/),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Submit", exact: true })).toBeVisible();

  // The stage now has a draw, so the draw-ready warning is gone.
  await page.goto(escrow("overview"));
  await expect(page.getByText("No warnings: nothing needs doing on escrow today.")).toBeVisible();
  await expect(warnings).toHaveCount(0);
});

test("submitting a draw without a certificate raises an alert warning", async () => {
  const { page } = ali;
  await page.goto(escrow("draws"));
  await page.getByRole("link", { name: FOUNDATIONS }).click();
  await page.getByRole("button", { name: "Submit", exact: true }).click();
  await expect(page.getByRole("button", { name: "Approve", exact: true })).toBeVisible();

  await page.goto(escrow("overview"));
  const warning = page.getByTestId("escrow-warning");
  await expect(warning).toHaveCount(1);
  await expect(warning.first()).toContainText(
    `The draw for ${FOUNDATIONS} was submitted without a certificate.`,
  );
  await expect(warning.first().getByRole("link", { name: "Open draw" })).toBeVisible();
});

test("vic (viewer) reads the escrow but cannot change it", async ({ browser }) => {
  test.setTimeout(120_000);
  const vic = await signInAs(browser, "vic", "/en/projects");
  const { page } = vic;
  try {
    await page.goto(escrow("setup"));
    await expect(
      page.getByText("Only a contracts manager or an admin can change the escrow setup."),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "Save account" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Add certificate" })).toHaveCount(0);

    await page.goto(escrow("draws"));
    await expect(page.getByRole("link", { name: FOUNDATIONS })).toBeVisible();
    await expect(page.getByRole("button", { name: "Prepare draw" })).toHaveCount(0);
  } finally {
    await vic.context.close();
  }
});
