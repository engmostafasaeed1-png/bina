import { expect, test, type Page } from "@playwright/test";

// Requires the local stack (docker compose up: Keycloak with the seeded realm) and `pnpm dev`.
const USER = process.env.E2E_USER ?? "ali@tenant-a.test";
const PASSWORD = process.env.E2E_PASSWORD ?? "";

async function signIn(page: Page) {
  await page.goto("/en/documents");
  // The portal redirects to Keycloak when there is no session.
  if (page.url().includes("/realms/")) {
    await page.getByLabel(/username or email/i).fill(USER);
    await page.getByLabel(/^password$/i).fill(PASSWORD);
    await page.getByRole("button", { name: /sign in/i }).click();
    await page.waitForURL(/localhost:3000/);
  }
}

test("shell renders in English and Arabic", async ({ page }) => {
  await signIn(page);

  await page.goto("/en/documents");
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
  await expect(page.getByRole("link", { name: "Contracts" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.screenshot({ path: "e2e/shell-en.png", fullPage: true });

  await page.goto("/ar/documents");
  await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
  await expect(page.getByRole("link", { name: "العقود" })).toHaveAttribute("aria-current", "page");
  await page.screenshot({ path: "e2e/shell-ar.png", fullPage: true });
});
