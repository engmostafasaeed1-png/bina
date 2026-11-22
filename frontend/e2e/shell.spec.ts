import { expect, test, type Page } from "@playwright/test";

// Requires the local stack (docker compose up: Keycloak with the seeded realm) and `pnpm dev`.
const USER = "ali@tenant-a.test";

async function signIn(page: Page) {
  const password = process.env.E2E_PASSWORD;
  if (!password) throw new Error("E2E_PASSWORD must be set to the password of " + USER);

  // The portal guard redirects to Keycloak when there is no session.
  await page.goto("/en/documents");
  await page.waitForURL(/\/realms\/bina\//);
  await page.locator("#username").fill(USER);
  await page.locator("#password").fill(password);
  await page.locator("#kc-login").click();
  await page.waitForURL(/localhost:3000\/en\/documents/);
}

test("shell renders in English and Arabic", async ({ page }) => {
  await signIn(page);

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
