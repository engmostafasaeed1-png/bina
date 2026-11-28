import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

// End-to-end smoke of the laptop stack. The demo users sign in with their emails (demo-admin@manara.local). Passwords come from laptop/tests/.smoke.env (git-ignored,
// never printed): OWNER_EMAIL, OWNER_PASSWORD, DEMO_PASSWORD.
function smokeEnv(): Record<string, string> {
  const file = path.join(__dirname, ".smoke.env");
  const values: Record<string, string> = {};
  for (const line of readFileSync(file, "utf8").split(/\r?\n/)) {
    const i = line.indexOf("=");
    if (i > 0 && !line.trim().startsWith("#")) values[line.slice(0, i).trim()] = line.slice(i + 1);
  }
  return values;
}
const env = smokeEnv();

/** A real sign-in through Keycloak under /auth, starting from a portal page. */
async function signIn(page: Page, username: string, password: string, start = "/en/overview") {
  await page.goto(start);
  await page.waitForURL(/\/auth\/realms\/manara\//);
  await page.locator("#username").fill(username);
  await page.locator("#password").fill(password);
  await page.locator("#kc-login").click();
  await page.waitForURL((url) => !url.pathname.startsWith("/auth/") && !url.pathname.includes("/auth/callback"));
}

test("demo-admin: overview, notices and the preview banner", async ({ page }) => {
  await signIn(page, "demo-admin@manara.local", env.DEMO_PASSWORD);
  // The sign-in went through Keycloak under /auth (the realm page was reached) and came back.
  expect(new URL(page.url()).pathname).toBe("/en/overview");

  const overview = page.getByTestId("overview");
  await expect(overview.getByRole("heading", { name: "Overview", level: 1 })).toBeVisible();

  // The portfolio strip: one card per project.
  await expect(page.getByTestId("portfolio-card").first()).toBeVisible();
  expect(await page.getByTestId("portfolio-card").count()).toBeGreaterThanOrEqual(1);

  // The Overview opens on the contractor project, which has the schedule and cost data (the
  // developer view, listed first, has none yet), without a click.
  await expect(page.getByRole("region", { name: /Dashboard of Package C2/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /Package C2/ })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  // The project dashboard: 8 tiles, a finish trend with at least 2 points, SPI and CPI numbers.
  await expect(page.getByTestId("overview-tile")).toHaveCount(8);
  await expect(page.getByTestId("finish-trend")).toBeVisible();
  expect(await page.getByTestId("trend-point").count()).toBeGreaterThanOrEqual(2);
  await expect(page.getByTestId("ev-spi")).toHaveText(/\d/);
  await expect(page.getByTestId("ev-cpi")).toHaveText(/\d/);
  // A believable job: a little over budget and a little behind (final review B-I1 / C-I3).
  for (const id of ["ev-spi", "ev-cpi"]) {
    const value = Number((await page.getByTestId(id).innerText()).match(/\d+(\.\d+)?/)![0]);
    expect(value, id).toBeGreaterThanOrEqual(0.85);
    expect(value, id).toBeLessThanOrEqual(1.05);
  }

  // Notices: "Watching the other side" with a late notice.
  await page.goto("/en/notices");
  const watching = page.getByTestId("watching");
  await expect(watching.getByRole("heading", { name: "Watching the other side" })).toBeVisible();
  await expect(watching).toContainText(/days? after the period ended|Received after the period ended/);

  // The preview banner, and exactly one while the preview is framed inside the app.
  await page.goto("/en/preview");
  const banner = page.getByTestId("preview-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText("Preview of features in development");
  const frame = page.frameLocator("iframe");
  await expect(frame.locator("body.framed")).toBeAttached();
  await expect(frame.locator("#banner")).toBeHidden();
  await expect(frame.locator("#langBtn")).toBeHidden();
  const visibleBanners = await page.evaluate(() => {
    const shown = (el: Element) => {
      const s = getComputedStyle(el);
      return s.display !== "none" && s.visibility !== "hidden";
    };
    const outer = [...document.querySelectorAll('[data-testid="preview-banner"]')].filter(shown).length;
    return outer;
  });
  expect(visibleBanners).toBe(1);
});

test("owner: platform menu, AI settings shows No key, test without a key", async ({ page }) => {
  await signIn(page, env.OWNER_EMAIL, env.OWNER_PASSWORD, "/en/platform/ai");
  await expect(page.getByRole("heading", { name: "AI settings", level: 1 })).toBeVisible();
  await expect(page.getByTestId("ai-status")).toHaveText("No key");
  // The platform menu is in the navigation.
  await expect(page.getByRole("link", { name: "AI settings" }).first()).toBeVisible();
  await expect(page.getByRole("link", { name: "Companies" }).first()).toBeVisible();
  // Testing the connection without a key says so, plainly.
  await page.getByRole("button", { name: "Test connection" }).click();
  await expect(page.getByText("No key is saved.").first()).toBeVisible();
});

test("demo-viewer: no overview tiles and no platform menu", async ({ page }) => {
  // Start listening before the sign-in: the nav follows the entitlements answer.
  const entitlements = page.waitForResponse(
    (r) => new URL(r.url()).pathname === "/api/me/entitlements" && r.status() === 200,
  );
  await signIn(page, "demo-viewer@manara.local", env.DEMO_PASSWORD);
  await entitlements;
  // Settled, positively: the viewer lands on the Overview, where the portal says the area is not
  // available to this role, and the licensed menu items have rendered.
  expect(new URL(page.url()).pathname).toBe("/en/overview");
  await expect(page.getByRole("heading", { name: "Coming soon", level: 1 })).toBeVisible();
  await expect(page.getByText("This area is not available yet.")).toBeVisible();
  const nav = page.getByRole("navigation", { name: "Main navigation" });
  await expect(nav.getByRole("link", { name: "Contracts" })).toBeVisible();
  // Only now, absence.
  await expect(page.getByTestId("overview")).toHaveCount(0);
  await expect(page.getByTestId("overview-tile")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "AI settings" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Companies" })).toHaveCount(0);
});

test("keycloak: only the manara realm is reachable under /auth", async ({ request }) => {
  const status = async (path: string) =>
    (await request.get(path, { maxRedirects: 0, failOnStatusCode: false })).status();
  expect(await status("/auth/admin/")).toBe(404);
  expect(await status("/auth/realms/master/")).toBe(404);
  expect(await status("/auth/realms/master/.well-known/openid-configuration")).toBe(404);
  // Matrix parameters must not slip past the allow-list (ruling T11-R2).
  expect(await status("/auth/admin;x=1/")).toBe(404);
  expect(await status("/auth/realms/master;x=1/")).toBe(404);
  expect(await status("/auth/realms/manara/.well-known/openid-configuration")).toBe(200);
});
