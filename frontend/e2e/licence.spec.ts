import { readFileSync } from "node:fs";
import path from "node:path";

import {
  apiAs,
  expect as baseExpect,
  readRegister,
  seedNoticesContract,
  test,
  type Api,
} from "./fixtures";
import { chooseLicenceFile, issueDevLicence, seatSwitch, TENANT_B } from "./licence";

// The licensing flow end to end, as ali (admin and contracts manager of tenant A). The set-up
// project licence.setup.ts has uploaded a 5-seat pooled licence and seated ali and pat. This
// spec seeds its own running clock (it runs before notices.spec on a fresh database) and always
// leaves a fresh active licence behind, so the specs after it find the module licensed.

const expect = baseExpect.configure({ timeout: 45_000 });
const shot = (name: string) => `e2e/screenshots/${name}.png`;

type UserRow = { user_id: string; email: string };

function today(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/**
 * A new contract with its register read, the 20.2.1 duty confirmed (the other duties stay
 * proposed, so the register page offers Confirm) and a running clock for it owned by ali.
 */
async function seedRunningClock(api: Api) {
  const seeded = await seedNoticesContract(api);
  await api.post(`/contracts/${seeded.contractId}/register`);
  const { duties } = await readRegister(api, seeded.contractId);
  const duty = duties.find((d) => d.clause_ref === "20.2.1" && d.period_unit !== null)!;
  await api.post(`/duties/${duty.id}/confirm`, {
    period_value: duty.period_value,
    period_unit: duty.period_unit,
    month_calendar: duty.period_unit === "months" ? (duty.month_calendar ?? "gregorian") : null,
  });
  const event = await api.post<{ id: string }>(`/contracts/${seeded.contractId}/events`, {
    duty_id: duty.id,
    what: "Licence e2e: instruction received",
    event_date: today(),
  });
  const { users } = await api.get<{ users: UserRow[] }>("/licence/seats");
  const ali = users.find((u) => u.email === "ali@tenant-a.test")!;
  const clock = await api.post<{ id: string }>(`/events/${event.id}/confirm`, {
    owner_user_id: ali.user_id,
  });
  return { ...seeded, clockId: clock.id };
}

test("licence: seats, refusals, read-only, renewal", async ({ page }) => {
  test.setTimeout(5 * 60_000);
  await page.goto("/en/admin/licence");
  await expect(page.getByRole("heading", { name: "Licence & seats" })).toBeVisible();
  const api = apiAs(page);

  try {
    const seeded = await seedRunningClock(api);

    // --- The admin screen: ali and pat hold 2 of 5 seats ------------------------------------
    await page.goto("/en/admin/licence");
    await expect(page.getByTestId("seat-usage")).toContainText("2 / 5");
    await page.screenshot({ path: shot("licence-admin-en"), fullPage: true });
    await page.goto("/ar/admin/licence");
    await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
    await expect(page.getByTestId("seat-usage")).toContainText("2 / 5");
    await page.screenshot({ path: shot("licence-admin-ar"), fullPage: true });

    // --- Two refusals ------------------------------------------------------------------------
    await page.goto("/en/admin/licence");
    await expect(page.getByTestId("seat-usage")).toContainText("2 / 5");
    await chooseLicenceFile(page, issueDevLicence({ tenant: TENANT_B }));
    await expect(page.getByText("This licence was issued to a different company.")).toBeVisible();
    await chooseLicenceFile(page, issueDevLicence({ issuedAt: "2020-01-01T00:00:00+00:00" }));
    await expect(
      page.getByText("This licence is not newer than the one already stored."),
    ).toBeVisible();
    await expect(page.getByTestId("seat-usage")).toContainText("2 / 5"); // nothing changed

    // --- ali frees their own seat: the register page asks for a seat -------------------------
    const registerUrl = `/en/contracts/${seeded.contractId}/register`;
    const confirmButtons = page.getByRole("button", { name: "Confirm", exact: true });
    await page.goto(registerUrl);
    await expect(page.getByRole("heading", { name: seeded.title })).toBeVisible();
    await expect(confirmButtons.first()).toBeVisible(); // seated: Confirm is offered
    await expect(page.getByText("Ask your admin for a seat")).toHaveCount(0);

    await page.goto("/en/admin/licence");
    const aliSeat = seatSwitch(page, "Ali");
    await expect(aliSeat).toHaveAttribute("aria-checked", "true");
    await aliSeat.click();
    await expect(aliSeat).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("seat-usage")).toContainText("1 / 5");

    await page.goto(registerUrl);
    await expect(page.getByText("Ask your admin for a seat")).toBeVisible();
    await expect(confirmButtons).toHaveCount(0);

    // --- ... and assigns it again --------------------------------------------------------------
    await page.goto("/en/admin/licence");
    await seatSwitch(page, "Ali").click();
    await expect(seatSwitch(page, "Ali")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("seat-usage")).toContainText("2 / 5");
    await page.goto(registerUrl);
    await expect(confirmButtons.first()).toBeVisible();
    await expect(page.getByText("Ask your admin for a seat")).toHaveCount(0);

    // --- A newer licence that ended 40 days ago (30 grace days): read-only --------------------
    await page.goto("/en/admin/licence");
    await expect(page.getByTestId("seat-usage")).toContainText("2 / 5");
    await chooseLicenceFile(
      page,
      issueDevLicence({ startsInDays: -400, endsInDays: -40, graceDays: 30 }),
    );
    await expect(page.getByTestId("upload-result")).toContainText("Licence accepted.");

    await page.goto("/en/notices");
    const banner = page.locator("[data-testid=licence-banner][data-kind=read_only]");
    await expect(banner).toContainText("New deadlines are no longer tracked");
    await expect(page.getByTestId(`deadline-${seeded.clockId}`)).toContainText("Clause 20.2.1");
    await page.screenshot({ path: shot("licence-read-only-en"), fullPage: true });

    await page.goto(`/en/notices/${seeded.clockId}`);
    await expect(page.getByTestId("calculation")).toBeVisible();
    await expect(page.getByRole("button", { name: "Mark sent" })).toBeVisible();

    await page.goto("/ar/notices");
    await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
    await expect(banner).toBeVisible();
    await expect(page.getByTestId(`deadline-${seeded.clockId}`)).toBeVisible();
    await page.screenshot({ path: shot("licence-read-only-ar"), fullPage: true });
  } finally {
    // A fresh active licence, issued after every file above, whatever happened: the specs that
    // follow need the module licensed. Through the API so it works from any page state.
    const file = issueDevLicence();
    await api.upload("/licence", {
      file: {
        name: path.basename(file),
        mimeType: "application/octet-stream",
        buffer: readFileSync(file),
      },
    });
  }
});
