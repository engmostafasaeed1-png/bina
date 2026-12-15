import path from "node:path";
import { readFileSync } from "node:fs";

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
  waitForEmail,
  type MailpitMessage,
} from "./fixtures";

// The whole notices flow, end to end. Needs the backend API with BINA_AI_BACKEND=fake, the
// worker scripted for the synthetic set (e2e/notices_harness.py worker), and Mailpit; CI starts
// them, locally see e2e/backend-in-docker.sh.

type ClockView = { id: string; clause_ref: string; due_dual_en: string; due_dual_ar: string };
type DeadlineView = ClockView & { status: string; parent_clock_id: string | null };

const SIGNED_COPY = path.resolve(__dirname, "../../backend/tests/fixtures/contract_en.pdf");
// Page loads in the dev server can be slow (first compile of a route, a cold API).
const expect = baseExpect.configure({ timeout: 45_000 });
const shot = (name: string) => `e2e/screenshots/${name}.png`;

/** Today on this device ("YYYY-MM-DD"), as the Mark sent form computes it. */
function today(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

test("notices: register, letter, clock, reminder email, draft, mark sent, follow-on", async ({
  browser,
}, testInfo) => {
  test.setTimeout(6 * 60_000);
  const script = noticesScript();

  // --- ali (contracts manager) reads and confirms the register ------------------------------
  const ali = await signInAs(browser, "ali");
  const aliApi = apiAs(ali.page);
  const seeded = await seedNoticesContract(aliApi);
  const page = ali.page;

  await page.goto(`/en/contracts/${seeded.contractId}/register`);
  await expect(page.getByRole("heading", { name: seeded.title })).toBeVisible();
  await page.getByRole("button", { name: "Read the register" }).click();
  const row = (clause: string) =>
    page.getByRole("row").filter({ has: page.getByRole("cell", { name: clause, exact: true }) });
  await expect(row("20.2.1").getByRole("button", { name: "Confirm" })).toBeVisible({
    timeout: 90_000,
  });
  // The Particular Conditions' 14 days, not the General Conditions' 28.
  await expect(row("20.2.1")).toContainText("14 calendar days");
  await row("20.2.1").getByRole("button", { name: "Confirm" }).click();
  await row("20.2.1").getByRole("button", { name: "Confirm duty" }).click();
  await expect(row("20.2.1")).toContainText("Confirmed");
  await expect(row("20.2.1")).toContainText("Leads to: 20.2.4");
  // The rest of the register (20.2.4 included) through the API, as the same user.
  await confirmRegister(aliApi, seeded.contractId);
  await page.reload();
  await expect(row("20.2.4")).toContainText("Confirmed");
  await page.screenshot({ path: shot("notices-register-en"), fullPage: true });
  await page.goto(`/ar/contracts/${seeded.contractId}/register`);
  await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
  await expect(row("20.2.1")).toContainText("مؤكَّد");
  await page.screenshot({ path: shot("notices-register-ar"), fullPage: true });

  // --- pat (project user) uploads a letter -------------------------------------------------
  const pat = await signInAs(browser, "pat", `/en/projects/${seeded.projectId}/contract`);
  await pat.page.goto(`/en/projects/${seeded.projectId}/contract?tab=letters`);
  const letterTitle = `${script.letter_title} ${seeded.contractId.slice(0, 8)}`;
  await pat.page.getByLabel("Letter (PDF)").setInputFiles(uniquePdf("letter.pdf", letterTitle));
  await pat.page.getByLabel("Title (optional)").fill(letterTitle);
  const filed = pat.page.waitForResponse(
    (r) => r.url().endsWith(`/projects/${seeded.projectId}/letters`) && r.status() === 202,
  );
  await pat.page.getByRole("button", { name: "Upload letter" }).click();
  const { letter_id: letterId } = (await (await filed).json()) as { letter_id: string };
  await expect(pat.page.getByText("Uploaded. ProjectPulse 3D AI is reading the letter.")).toBeVisible();
  await pat.context.close();

  // --- ali confirms the 20.2.1 event with owner pat ----------------------------------------
  await page.goto(`/en/letters/${letterId}`);
  const card = page.locator("li[data-testid^=event-]").filter({ hasText: script.what });
  await expect(card).toBeVisible({ timeout: 90_000 });
  await expect(card).toContainText("Duty: clause 20.2.1");
  await page.screenshot({ path: shot("notices-event-review-en"), fullPage: true });
  await page.goto(`/ar/letters/${letterId}`);
  await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
  await expect(card).toBeVisible();
  await page.screenshot({ path: shot("notices-event-review-ar"), fullPage: true });

  await page.goto(`/en/letters/${letterId}`);
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card.getByLabel("Start date")).toHaveValue(script.event_date);
  const owner = card.getByLabel("Owner");
  const patOption = owner.locator("option", { hasText: USERS.pat.email });
  await owner.selectOption((await patOption.getAttribute("value"))!);
  const confirmed = page.waitForResponse(
    (r) => /\/events\/[0-9a-f-]+\/confirm$/.test(r.url()) && r.status() === 201,
  );
  await card.getByRole("button", { name: "Start the clock" }).click();
  const clock = (await (await confirmed).json()) as ClockView;
  await expect(card.getByTestId("clock-started")).toContainText(`Due ${clock.due_dual_en}`);

  // --- Deadlines shows it, with the due date in both calendars ------------------------------
  await page.goto("/en/notices");
  const deadline = page.getByTestId(`deadline-${clock.id}`);
  await expect(deadline).toContainText("Clause 20.2.1");
  await expect(deadline).toContainText(`Due ${clock.due_dual_en}`);
  expect(clock.due_dual_en).toMatch(/\d{4}.*\d{4}/); // Gregorian and Hijri years
  await expect(deadline).toContainText(/Owner: .*Pat/);
  await page.screenshot({ path: shot("notices-deadlines-en"), fullPage: true });
  await page.goto("/ar/notices");
  await expect(page.getByTestId(`deadline-${clock.id}`)).toContainText(clock.due_dual_ar);
  await page.screenshot({ path: shot("notices-deadlines-ar"), fullPage: true });

  // --- The worker emailed the owner and the contracts managers, with no letter text ---------
  // Due 15 Sep 2026 has passed, so the passed steps are skipped and one new_deadline email goes
  // out at once (a d14 email when the due date is still ahead).
  const email: MailpitMessage = await waitForEmail(
    (subject) => /^(New deadline|Reminder): 20\.2\.1 /.test(subject),
    (m) => m.Text.includes(`/en/notices/${clock.id}`),
  );
  const to = email.To.map((a) => a.Address.toLowerCase());
  expect(to).toContain(USERS.pat.email);
  expect(to).toContain(USERS.ali.email); // the tenant's contracts manager
  const forbidden = [
    script.what,
    script.trigger_20_2_1,
    "raft foundation",
    "pad footings",
    "B-S-101",
    "soil report",
  ];
  for (const part of [email.Subject, email.Text, email.HTML]) {
    for (const text of forbidden) expect(part).not.toContain(text);
  }

  // --- Clock detail; vic (viewer) sees Deadlines and the clock with no actions --------------
  await page.goto(`/en/notices/${clock.id}`);
  await expect(page.getByTestId("calculation")).toBeVisible();
  await page.screenshot({ path: shot("notices-clock-en"), fullPage: true });
  await page.goto(`/ar/notices/${clock.id}`);
  await expect(page.getByTestId("calculation")).toBeVisible();
  await page.screenshot({ path: shot("notices-clock-ar"), fullPage: true });

  const vic = await signInAs(browser, "vic");
  await expect(vic.page.getByTestId(`deadline-${clock.id}`)).toContainText("Clause 20.2.1");
  await expect(vic.page.getByRole("button", { name: "Confirm" })).toHaveCount(0);
  await vic.page.goto(`/en/notices/${clock.id}`);
  await expect(vic.page.getByTestId("calculation")).toBeVisible();
  await expect(
    vic.page.getByText("You can view this deadline. Only contracts managers can change it."),
  ).toBeVisible();
  await expect(vic.page.getByRole("button", { name: "Mark sent" })).toHaveCount(0);
  await vic.page.getByRole("tab", { name: "Letter draft" }).click();
  await expect(vic.page.getByText("Only contracts managers can draft letters.")).toBeVisible();
  await expect(vic.page.getByRole("button", { name: "Draft the letter" })).toHaveCount(0);

  // --- ali drafts the letter and downloads the .docx ---------------------------------------
  await page.goto(`/en/notices/${clock.id}`);
  await page.getByRole("tab", { name: "Letter draft" }).click();
  await page.getByRole("button", { name: "Draft the letter" }).click();
  await expect(page.getByTestId("draft-not-sent")).toHaveText("Draft — not sent", {
    timeout: 90_000,
  });
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "Download Word file (.docx)" }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/\.docx$/);
  const docx = testInfo.outputPath(download.suggestedFilename());
  await download.saveAs(docx);
  expect(readFileSync(docx).subarray(0, 2).toString("latin1")).toBe("PK"); // a zip (OOXML)

  // --- Mark sent with the signed copy (POST /clocks/{id}/signed-copy) ------------------------
  await page.getByRole("tab", { name: "General" }).click();
  await page.getByRole("button", { name: "Mark sent" }).click();
  await page.getByLabel("Date sent").fill(today());
  await page
    .getByLabel("Signed copy (PDF)")
    .setInputFiles(uniquePdf(SIGNED_COPY, "Signed notice 20.2.1"));
  const signedCopy = page.waitForResponse(
    (r) => r.url().endsWith(`/clocks/${clock.id}/signed-copy`) && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Mark as sent" }).click();
  expect((await signedCopy).ok()).toBe(true);
  await expect(
    page.getByText("One follow-on clock was proposed. Confirm it under Needs confirmation."),
  ).toBeVisible();

  // --- The follow-on 20.2.4 clock waits under Needs confirmation ----------------------------
  const followOn = (await aliApi.get<DeadlineView[]>("/deadlines")).find(
    (d) => d.parent_clock_id === clock.id,
  );
  expect(followOn).toMatchObject({ clause_ref: "20.2.4", status: "proposed" });
  await page.goto("/en/notices");
  const proposed = page.getByTestId("needs-confirmation").getByTestId(`deadline-${followOn!.id}`);
  await expect(proposed).toContainText("Clause 20.2.4");
  await expect(proposed.getByRole("button", { name: "Confirm" })).toBeVisible();
  await page.screenshot({ path: shot("notices-deadlines-follow-on-en"), fullPage: true });

  await vic.page.goto("/en/notices");
  const vicProposed = vic.page
    .getByTestId("needs-confirmation")
    .getByTestId(`deadline-${followOn!.id}`);
  await expect(vicProposed).toContainText("Clause 20.2.4");
  await expect(vic.page.getByRole("button", { name: "Confirm" })).toHaveCount(0);

  await vic.context.close();
  await ali.context.close();
});
