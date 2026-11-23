import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { expect, test as setup } from "@playwright/test";

import { assertFakeAiBackend, rootEnv } from "./env";
import { SESSION_FILE, STORAGE_STATE } from "./paths";

// Checked again here (the config checks at load) so a run of this project alone also refuses.
assertFakeAiBackend();

// Signs in once through Keycloak as the dev user and saves the session for every spec.
// The portal keeps its OIDC user in sessionStorage, which Playwright's storage state does not
// cover, so it is saved separately and restored by e2e/fixtures.ts.
const USER = "ali@tenant-a.test";

/** The dev-only password from the repo-root .env (or E2E_PASSWORD). Never logged. */
function devPassword(): string {
  const password = process.env.E2E_PASSWORD || rootEnv("ALI_PASSWORD");
  if (password) return password;
  throw new Error("Set ALI_PASSWORD in the repo-root .env (or E2E_PASSWORD) to sign in as " + USER);
}

setup("sign in as ali", async ({ page }) => {
  await page.goto("/en/documents"); // the portal guard redirects to Keycloak
  await page.waitForURL(/\/realms\/bina\//);
  await page.locator("#username").fill(USER);
  await page.locator("#password").fill(devPassword());
  await page.locator("#kc-login").click();
  await page.waitForURL(/localhost:3000\/en\/documents/);
  await expect(page.getByRole("heading", { name: "Contracts" })).toBeVisible();

  mkdirSync(path.dirname(STORAGE_STATE), { recursive: true });
  await page.context().storageState({ path: STORAGE_STATE });
  const session = await page.evaluate(() => ({ ...window.sessionStorage }));
  writeFileSync(SESSION_FILE, JSON.stringify({ origin: new URL(page.url()).origin, session }));
});
