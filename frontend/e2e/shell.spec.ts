import { expect, test } from "./fixtures";

// Requires the local stack (docker compose up) and a session from e2e/auth.setup.ts.
test("shell renders in English and Arabic", async ({ page }) => {
  await page.goto("/en/documents");

  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
  await expect(page.getByRole("link", { name: "Documents" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.screenshot({ path: "e2e/screenshots/shell-en.png", fullPage: true });

  await page.goto("/ar/documents");
  await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
  await expect(page.getByRole("link", { name: "المستندات" })).toHaveAttribute("aria-current", "page");
  await page.screenshot({ path: "e2e/screenshots/shell-ar.png", fullPage: true });
});
