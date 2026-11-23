import { readFileSync, mkdirSync, writeFileSync, existsSync } from "node:fs";
import path from "node:path";

import { expect, test as setup } from "@playwright/test";

import { SESSION_FILE, STORAGE_STATE } from "./paths";

// Signs in once through Keycloak as the dev user and saves the session for every spec.
// The portal keeps its OIDC user in sessionStorage, which Playwright's storage state does not
// cover, so it is saved separately and restored by e2e/fixtures.ts.
const USER = "ali@tenant-a.test";

/** The dev-only password from the repo-root .env (or E2E_PASSWORD). Never logged. */
function devPassword(): string {
  if (process.env.E2E_PASSWORD) return process.env.E2E_PASSWORD;
  const envFile = path.resolve(__dirname, "../../.env");
  if (existsSync(envFile)) {
    const line = readFileSync(envFile, "utf8")
      .split(/\r?\n/)
      .find((l) => l.startsWith("ALI_PASSWORD="));
    if (line) return line.slice("ALI_PASSWORD=".length).trim();
  }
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
