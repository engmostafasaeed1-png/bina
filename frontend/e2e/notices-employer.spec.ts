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
} from "./fixtures";

// A developer's (employer's) notices, end to end: the register read for the employer, the
// Contractor's late Notice of Claim, the period we watch and our own reply clock. Needs the
// same backend, scripted worker and Mailpit as notices.spec.ts (see e2e/notices_harness.py).

type ClockView = { id: string; clause_ref: string; due_dual_en: string; late_by_days?: number };
type EventView = { id: string; kind: string; event_date: string | null };

// Page loads in the dev server can be slow (first compile of a route, a cold API).
const expect = baseExpect.configure({ timeout: 45_000 });
const shot = (name: string) => `e2e/screenshots/${name}.png`;
const LATE = "Received 9 days after the period ended.";
const CHECK = "Check this with your contracts team.";

/** `iso` ("YYYY-MM-DD") moved by `days` calendar days. */
function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

test("a developer's notices: their late Notice of Claim is watched, our reply is drafted", async ({
  browser,
}) => {
  test.setTimeout(6 * 60_000);
  const script = noticesScript().employer;

  // --- ali (contracts manager) sets the project's role and reads the register --------------
  const ali = await signInAs(browser, "ali");
  const aliApi = apiAs(ali.page);
  const seeded = await seedNoticesContract(aliApi, "employer");
  const page = ali.page;

  // The project form has no role, so it is set on the PMO settings screen.
  await page.goto(`/en/projects/${encodeURIComponent(seeded.projectId)}/settings`);
  await page.getByRole("radio", { name: "Developer (employer)" }).check();
  await page.getByRole("button", { name: "Save role" }).click();
  await expect(page.getByText("Role saved.")).toBeVisible();

  await page.goto(`/en/contracts/${seeded.contractId}/register`);
  await expect(page.getByRole("heading", { name: seeded.title })).toBeVisible();
  await page.getByRole("button", { name: "Read the register" }).click();
  const rows = (clause: string) =>
    page.getByRole("row").filter({ has: page.getByRole("cell", { name: clause, exact: true }) });
  const owedBy = (clause: string, side: "Us" | "Other side") =>
    rows(clause).filter({ has: page.getByTestId("owed-by").getByText(side, { exact: true }) });
  await expect(owedBy("20.2.1", "Us").getByRole("button", { name: "Confirm" })).toBeVisible({
    timeout: 90_000,
  });
  await expect(page.getByText("Read for: Developer (employer)")).toBeVisible();
  // A Notice of Claim either Party gives: ours and the Contractor's, one row each.
  await expect(rows("20.2.1")).toHaveCount(2);
  await expect(owedBy("20.2.1", "Other side")).toHaveCount(1);
  // The Engineer acts for us; the Contractor's own periods are the other side's.
  await expect(owedBy("20.2.2", "Us")).toHaveCount(1);
  await expect(owedBy("4.12.1", "Other side")).toHaveCount(1);
  await expect(owedBy("16.1", "Other side")).toHaveCount(1);
  await confirmRegister(aliApi, seeded.contractId);
  await page.reload();
  await expect(owedBy("20.2.1", "Other side")).toContainText("Confirmed");
  await expect(owedBy("20.2.2", "Us")).toContainText("Confirmed");
  await page.screenshot({ path: shot("notices-employer-register-en"), fullPage: true });

  // --- pat (project user) uploads the Contractor's Notice of Claim --------------------------
  const pat = await signInAs(browser, "pat", `/en/projects/${seeded.projectId}/contract`);
  await pat.page.goto(`/en/projects/${seeded.projectId}/contract?tab=letters`);
  const letterTitle = `${script.letter_title} ${seeded.contractId.slice(0, 8)}`;
  await pat.page
    .getByLabel("Letter (PDF)")
    .setInputFiles(uniquePdf("letter_employer.pdf", letterTitle));
  await pat.page.getByLabel("Title (optional)").fill(letterTitle);
  const filed = pat.page.waitForResponse(
    (r) => r.url().endsWith(`/projects/${seeded.projectId}/letters`) && r.status() === 202,
  );
  await pat.page.getByRole("button", { name: "Upload letter" }).click();
  const { letter_id: letterId } = (await (await filed).json()) as { letter_id: string };
  await pat.context.close();

  // --- ali sees two events: their own notice, and the notice we may answer ------------------
  await page.goto(`/en/letters/${letterId}`);
  const theirCard = page.locator("li[data-testid^=event-]").filter({ hasText: script.their_what });
  const ourCard = page.locator("li[data-testid^=event-]").filter({ hasText: script.our_what });
  await expect(theirCard).toBeVisible({ timeout: 90_000 });
  await expect(ourCard).toBeVisible();
  await expect(theirCard).toContainText("Their notice");
  await expect(theirCard).toContainText("Duty: clause 20.2.1");
  await expect(ourCard).toContainText("Received notice");
  await expect(ourCard).toContainText("Reply needed");
  await expect(ourCard).toContainText("Duty: clause 20.2.2");
  await page.screenshot({ path: shot("notices-employer-events-en"), fullPage: true });

  // Their notice: its start is the awareness date the letter states (ruling F12).
  const events = await aliApi.get<EventView[]>(`/contracts/${seeded.contractId}/events`);
  const their = events.find((e) => e.kind === "other_side_notice" && e.event_date !== null)!;
  const aware = addDays(their.event_date!, -script.aware_before_letter_days);
  const patOf = async (card: typeof theirCard) => {
    const owner = card.getByLabel("Owner");
    const option = owner.locator("option", { hasText: USERS.pat.email });
    await owner.selectOption((await option.getAttribute("value"))!);
  };
  const confirmed = () =>
    page.waitForResponse(
      (r) => /\/events\/[0-9a-f-]+\/confirm$/.test(r.url()) && r.status() === 201,
    );

  await theirCard.getByRole("button", { name: "Confirm" }).click();
  await expect(theirCard.getByText("Record the other side's notice")).toBeVisible();
  await theirCard.getByLabel("Start of their period (optional)").fill(aware);
  await patOf(theirCard);
  const theirResponse = confirmed();
  const record = theirCard.getByRole("button", { name: "Record the notice" });
  await expect(record).toBeEnabled();
  await record.click();
  const watching = (await (await theirResponse).json()) as ClockView;
  expect(watching.late_by_days).toBe(9);
  await expect(theirCard.getByTestId("notice-recorded")).toContainText(LATE);
  await expect(theirCard.getByTestId("notice-recorded")).toContainText(CHECK);

  // Our reply (20.2.2): a clock of ours from the day the notice came.
  await ourCard.getByRole("button", { name: "Confirm" }).click();
  await expect(ourCard.getByLabel("Start date")).toHaveValue(their.event_date!);
  await patOf(ourCard);
  const ourResponse = confirmed();
  const start = ourCard.getByRole("button", { name: "Start the clock" });
  await expect(start).toBeEnabled();
  await start.click();
  const reply = (await (await ourResponse).json()) as ClockView;
  expect(reply.clause_ref).toBe("20.2.2");
  await expect(ourCard.getByTestId("clock-started")).toContainText(`Due ${reply.due_dual_en}`);

  // --- Deadlines: our reply under Our deadlines, their notice under Watching -----------------
  await page.goto("/en/notices");
  const ours = page.getByRole("region", { name: "Our deadlines" });
  const watched = page.getByTestId("watching");
  await expect(ours.getByTestId(`deadline-${reply.id}`)).toContainText("Clause 20.2.2");
  await expect(watched.getByTestId(`deadline-${reply.id}`)).toHaveCount(0);
  await expect(watched).toContainText("Watching the other side");
  const watchedCard = watched.getByTestId("received-list").getByTestId(`deadline-${watching.id}`);
  await expect(watchedCard).toContainText("Clause 20.2.1");
  await expect(watchedCard.getByTestId("lateness")).toHaveText(`${LATE} ${CHECK}`);
  await expect(ours.getByTestId(`deadline-${watching.id}`)).toHaveCount(0);
  await page.screenshot({ path: shot("notices-employer-deadlines-en"), fullPage: true });

  // --- The watching clock: nothing of ours to draft, sign or mark sent ----------------------
  await page.goto(`/en/notices/${watching.id}`);
  await expect(page.getByTestId("watching-note")).toBeVisible();
  await expect(page.getByTestId("general").getByTestId("lateness")).toHaveText(`${LATE} ${CHECK}`);
  await expect(page.getByRole("tab", { name: "General" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Letter draft" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Draft the letter" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Mark sent" })).toHaveCount(0);
  await expect(page.getByLabel("Signed copy (PDF)")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Record their notice" })).toHaveCount(0);
  await page.screenshot({ path: shot("notices-employer-watching-en"), fullPage: true });

  // The same clock in Arabic, on Deadlines and in its detail.
  await page.goto("/ar/notices");
  await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
  await expect(
    page.getByTestId("watching").getByTestId(`deadline-${watching.id}`).getByTestId("lateness"),
  ).toBeVisible();
  await page.screenshot({ path: shot("notices-employer-deadlines-ar"), fullPage: true });
  await page.goto(`/ar/notices/${watching.id}`);
  await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
  await expect(page.getByTestId("watching-note")).toBeVisible();
  await expect(page.getByTestId("general").getByTestId("lateness")).toBeVisible();
  await page.screenshot({ path: shot("notices-employer-watching-ar"), fullPage: true });

  // --- Our 20.2.2 reply can be drafted -----------------------------------------------------
  await page.goto(`/en/notices/${reply.id}`);
  await expect(page.getByTestId("watching-note")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Mark sent" })).toBeVisible();
  await page.getByRole("tab", { name: "Letter draft" }).click();
  await page.getByRole("button", { name: "Draft the letter" }).click();
  await expect(page.getByTestId("draft-not-sent")).toHaveText("Draft — not sent", {
    timeout: 90_000,
  });
  await page.screenshot({ path: shot("notices-employer-reply-draft-en"), fullPage: true });

  await ali.context.close();
});
