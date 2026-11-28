import { assertFakeAiBackend } from "./env";
import { expect, test as setup } from "./fixtures";
import { chooseLicenceFile, issueDevLicence, seatSwitch } from "./licence";

// Checked again here (the config checks at load) so a run of this project alone also refuses.
assertFakeAiBackend();

// Since the licensing work the portal needs a licence: the menus and the home page follow
// /me/entitlements. As ali (admin) this uploads a pooled licence for tenant A with both modules,
// notices_claims and pmo (5 seats, issued now, running for a year), and gives ali and pat a
// seat, so the specs (documents, notices, shell, pmo) work on a fresh database. Safe to repeat: a newer licence
// is accepted each time, and a seat that is already assigned is left alone.
setup("licence and seats for tenant A", async ({ page }) => {
  await page.goto("/en/admin/licence");
  await expect(page.getByRole("heading", { name: "Licence & seats" })).toBeVisible();

  await chooseLicenceFile(page, issueDevLicence());
  await expect(page.getByTestId("upload-result")).toContainText("Licence accepted.");

  for (const person of ["Ali", "Pat"]) {
    const toggle = seatSwitch(page, person);
    await expect(toggle).toBeVisible();
    if ((await toggle.getAttribute("aria-checked")) !== "true") await toggle.click();
    await expect(toggle).toHaveAttribute("aria-checked", "true");
  }
  await expect(page.getByTestId("seat-usage")).toContainText("2 / 5");
});
