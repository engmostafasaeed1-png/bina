import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "./fixtures";

// Needs the backend with BINA_AI_BACKEND=fake (started by playwright.config.ts).
const FIXTURES = path.resolve(__dirname, "../../backend/tests/fixtures");

/** contract_en.pdf with a trailing comment, so each upload has unique bytes (no duplicate 409). */
function uniquePdf() {
  const title = `Contract ${randomUUID().slice(0, 8)}`;
  const original = readFileSync(path.join(FIXTURES, "contract_en.pdf"));
  const buffer = Buffer.concat([original, Buffer.from(`\n%% e2e ${randomUUID()}\n`)]);
  return { title, file: { name: `${title}.pdf`, mimeType: "application/pdf", buffer } };
}

for (const locale of ["en", "ar"] as const) {
  const t =
    locale === "en"
      ? { upload: "Upload document", ask: "Ask", chip: /p\. 1/ }
      : { upload: "رفع مستند", ask: "اسأل", chip: /ص 1/ };

  test(`upload, list, open and ask with a cited answer (${locale})`, async ({ page }) => {
    const { title, file } = uniquePdf();
    await page.goto(`/${locale}/documents`);
    await expect(page.getByRole("button", { name: t.upload })).toBeVisible();

    await page.locator("input[type=file]").setInputFiles(file);
    const row = page.getByRole("link", { name: title });
    await expect(row).toBeVisible();
    await page.screenshot({ path: `e2e/screenshots/documents-list-${locale}.png`, fullPage: true });

    await row.click();
    await expect(page).toHaveURL(new RegExp(`/${locale}/documents/[0-9a-f-]{36}$`));
    await expect(page.getByRole("heading", { name: title })).toBeVisible();

    await page.locator("#question").fill("What is the contract period?");
    await page.getByRole("button", { name: t.ask }).click();

    const answer = page.getByTestId("answer");
    await expect(answer.getByText("Fake answer.")).toBeVisible();
    const chip = answer.getByRole("button", { name: t.chip });
    await expect(chip).toBeVisible();
    await chip.click();
    await expect(chip).toHaveAttribute("aria-expanded", "true");
    await expect(answer.getByRole("region")).not.toBeEmpty();
    await page.screenshot({ path: `e2e/screenshots/answer-${locale}.png`, fullPage: true });
  });
}

for (const [locale, message] of [
  ["en", "This file isn't a PDF. Upload a PDF document."],
  ["ar", "هذا الملف ليس بصيغة PDF. ارفع مستند PDF."],
] as const) {
  test(`a PNG renamed .pdf is rejected with a localised message (${locale})`, async ({ page }) => {
    await page.goto(`/${locale}/documents`);
    await page.locator("input[type=file]").setInputFiles(path.join(FIXTURES, "not_a_pdf.pdf"));
    await expect(page.getByRole("alert").filter({ hasText: message })).toBeVisible();
  });
}

test("an empty list shows the hazard-stripe empty state", async ({ page }) => {
  await page.route("**/api/documents", (route) =>
    route.request().method() === "GET" ? route.fulfill({ json: [] }) : route.continue(),
  );
  await page.goto("/en/documents");
  await expect(page.getByText("Upload your first contract")).toBeVisible();
  await page.screenshot({ path: "e2e/screenshots/documents-empty-en.png", fullPage: true });
  await page.goto("/ar/documents");
  await expect(page.getByText("ارفع أول عقد")).toBeVisible();
  await page.screenshot({ path: "e2e/screenshots/documents-empty-ar.png", fullPage: true });
});
