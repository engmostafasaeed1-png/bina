import { randomUUID } from "node:crypto";

import type { Browser, BrowserContext, Page } from "@playwright/test";

import {
  apiAs,
  confirmRegister,
  expect as baseExpect,
  noticesScript,
  seedNoticesContract,
  signInAs,
  test,
  uniquePdf,
  USERS,
  type SeededContract,
} from "./fixtures";

// Claims review on a developer's (employer's) project, end to end. A claim is opened when the
// other side's notice is confirmed on a letter: the scripted worker (e2e/notices_harness.py)
// reads the Contractor's Notice of Claim SBC-0231 into two events, ali records the other side's
// notice (nine days late) and the claim appears under Contract > Claims. ali reviews it (the
// timing, our clocks, the evidence, the response) and changes its status, claimed days and
// activity codes; pat (project user) may read it but not change it.

test.describe.configure({ mode: "serial" });

// Page loads in the dev server can be slow (first compile of a route, a cold API).
const expect = baseExpect.configure({ timeout: 45_000 });
const TAG = randomUUID().slice(0, 8);

type EventView = { id: string; kind: string; event_date: string | null };

let ali: { context: BrowserContext; page: Page };
let pat: { context: BrowserContext; page: Page };
let seeded: SeededContract;
let claimTitle: string;
let claimUrl: string;

/** `iso` ("YYYY-MM-DD") moved by `days` calendar days. */
function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

const claimsTab = (projectId: string) => `/en/projects/${projectId}/contract?tab=claims`;

async function signIn(browser: Browser, who: "ali" | "pat") {
  return signInAs(browser, who, "/en/projects");
}

test.beforeAll(async ({ browser }) => {
  ali = await signIn(browser, "ali");
  pat = await signIn(browser, "pat");
});

test.afterAll(async () => {
  await ali?.context.close();
  await pat?.context.close();
});

test("a project with no confirmed notice of the other side has no claims", async () => {
  const { page } = ali;
  seeded = await seedNoticesContract(apiAs(page), "employer");
  // The project form has no role: the developer's side is set on the PMO settings screen.
  await page.goto(`/en/projects/${encodeURIComponent(seeded.projectId)}/settings`);
  await page.getByRole("radio", { name: "Developer (employer)" }).check();
  await page.getByRole("button", { name: "Save role" }).click();
  await expect(page.getByText("Role saved.")).toBeVisible();

  await page.goto(claimsTab(seeded.projectId));
  await expect(page.getByRole("heading", { name: "Claims", exact: true })).toBeVisible();
  await expect(
    page.getByText("No claims yet. A claim is opened when you confirm the other side's notice"),
  ).toBeVisible();
});

test("ali confirms the other side's notice on a letter and a claim is opened", async () => {
  test.setTimeout(6 * 60_000);
  const { page } = ali;
  const api = apiAs(page);
  const script = noticesScript().employer;
  claimTitle = script.their_what;

  // The register is read for the developer and confirmed.
  await page.goto(`/en/contracts/${seeded.contractId}/register`);
  await page.getByRole("button", { name: "Read the register" }).click();
  await expect(page.getByText("Read for: Developer (employer)")).toBeVisible({ timeout: 90_000 });
  await confirmRegister(api, seeded.contractId);

  // The Contractor's Notice of Claim is uploaded; the worker reads two events from it.
  await page.goto(`/en/projects/${seeded.projectId}/contract?tab=letters`);
  const letterTitle = `${script.letter_title} ${seeded.contractId.slice(0, 8)}`;
  await page
    .getByLabel("Letter (PDF)")
    .setInputFiles(uniquePdf("letter_employer.pdf", letterTitle));
  await page.getByLabel("Title (optional)").fill(letterTitle);
  const filed = page.waitForResponse(
    (r) => r.url().endsWith(`/projects/${seeded.projectId}/letters`) && r.status() === 202,
  );
  await page.getByRole("button", { name: "Upload letter" }).click();
  const { letter_id: letterId } = (await (await filed).json()) as { letter_id: string };

  await page.goto(`/en/letters/${letterId}`);
  const theirCard = page.locator("li[data-testid^=event-]").filter({ hasText: script.their_what });
  await expect(theirCard).toBeVisible({ timeout: 90_000 });
  await expect(theirCard).toContainText("Their notice");

  // Recording their notice starts its watched period at the awareness date the letter states:
  // nine days before the period ended, so it is late.
  const events = await api.get<EventView[]>(`/contracts/${seeded.contractId}/events`);
  const their = events.find((e) => e.kind === "other_side_notice" && e.event_date !== null)!;
  const aware = addDays(their.event_date!, -script.aware_before_letter_days);
  await theirCard.getByRole("button", { name: "Confirm" }).click();
  await expect(theirCard.getByText("Record the other side's notice")).toBeVisible();
  await theirCard.getByLabel("Start of their period (optional)").fill(aware);
  const owner = theirCard.getByLabel("Owner");
  const option = owner.locator("option", { hasText: USERS.ali.email });
  await owner.selectOption((await option.getAttribute("value"))!);
  const record = theirCard.getByRole("button", { name: "Record the notice" });
  await expect(record).toBeEnabled();
  await record.click();
  await expect(theirCard.getByTestId("notice-recorded")).toBeVisible();
});

test("the claim is listed with its timing and status", async () => {
  const { page } = ali;
  await page.goto(claimsTab(seeded.projectId));
  const row = page.getByRole("row").filter({ hasText: claimTitle });
  await expect(row).toBeVisible();
  await expect(row).toContainText("9 days late");
  await expect(row).toContainText("Not stated"); // the letter names no claimed days
  await expect(row).toContainText("Open");
  await expect(page.getByRole("region", { name: "Claims at a glance" })).toBeVisible();

  // The "Only notified late" filter keeps it; searching for something else drops it.
  await page.getByLabel("Only notified late").check();
  await expect(row).toBeVisible();
  await page.getByLabel("Only notified late").uncheck();
  await page.getByLabel("Search claims by title").fill(`no such claim ${TAG}`);
  await expect(page.getByText("No claims match these filters.")).toBeVisible();
  await page.getByLabel("Search claims by title").fill("");
  await expect(row).toBeVisible();

  await row.getByRole("link", { name: claimTitle }).click();
  await expect(page).toHaveURL(/\/claims\/[0-9a-f-]{36}$/);
  claimUrl = new URL(page.url()).pathname;
});

test("ali reviews the claim: timing, clocks, evidence, basis and response", async () => {
  const { page } = ali;
  await page.goto(claimUrl);
  await expect(page.getByRole("heading", { level: 1, name: claimTitle })).toBeVisible();

  const timing = page.getByRole("region", { name: "Timing" });
  await expect(timing.getByText("Their notice received")).toBeVisible();
  await expect(timing).toContainText("9 days late");
  await expect(page.getByTestId("claim-evidence-line")).toHaveText(
    "Dates and float are evidence. The decision is yours and your Engineer's.",
  );

  for (const name of ["Our clocks", "Schedule evidence", "Contract basis", "Response"]) {
    await expect(page.getByRole("region", { name })).toBeVisible();
  }
  // No schedule was imported and no activity is named yet.
  await expect(page.getByText("This claim names no schedule activity.")).toBeVisible();
  await expect(page.getByRole("link", { name: "All claims of the project" })).toBeVisible();
});

test("ali changes the status, claimed days and activity codes; the list follows", async () => {
  const { page } = ali;
  await page.goto(claimUrl);
  const form = page
    .locator("form")
    .filter({ has: page.getByRole("heading", { name: "Review", exact: true }) });
  await expect(form.getByRole("button", { name: "Save" })).toBeDisabled(); // nothing changed yet

  await form.getByLabel("Status").selectOption("under_review");
  await form.getByLabel("Claimed days").fill("14");
  await form.getByLabel("Schedule activity codes").fill("A010, A020");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(form.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();

  // The claim comes back read again: the pill, the claimed days and the evidence per code.
  await expect(page.getByRole("region", { name: "Timing" })).toContainText("14 days");
  await expect(page.getByTestId("claim-activity")).toHaveCount(2);
  await expect(page.getByTestId("claim-activity").first()).toContainText("A010");
  await expect(
    page.getByText("No schedule update has been imported for this project.").first(),
  ).toBeVisible();

  // A claimed-days value that is not a whole number is refused before anything is sent.
  await form.getByLabel("Claimed days").fill("1.5");
  await expect(form.getByText("Enter a whole number of days, or leave it empty.")).toBeVisible();
  await expect(form.getByRole("button", { name: "Save" })).toBeDisabled();

  await page.goto(claimsTab(seeded.projectId));
  const row = page.getByRole("row").filter({ hasText: claimTitle });
  await expect(row).toContainText("Under review");
  await expect(row).toContainText("14 days");
});

test("pat (project user) reads the claim but has no way to change it", async () => {
  const { page } = pat;
  await page.goto(claimUrl);
  await expect(page.getByRole("heading", { level: 1, name: claimTitle })).toBeVisible();
  await expect(page.getByRole("region", { name: "Timing" })).toContainText("9 days late");
  await expect(page.getByRole("heading", { name: "Review", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Save" })).toHaveCount(0);
});
