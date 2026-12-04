import { apiAs, expect, signInAs, test } from "./fixtures";

// Requires the local stack (docker compose up) and a session from e2e/auth.setup.ts.
test("shell renders in English and Arabic", async ({ page }) => {
  await page.goto("/en/documents");

  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
  const menu = page.getByRole("navigation", { name: "Main navigation" });
  await expect(menu.getByRole("link", { name: "Documents" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await page.screenshot({ path: "e2e/screenshots/shell-en.png", fullPage: true });

  await page.goto("/ar/documents");
  await expect(page.locator("html[dir=rtl]")).toHaveCount(1);
  await expect(
    page.getByRole("navigation", { name: "التنقل الرئيسي" }).getByRole("link", {
      name: "المستندات",
    }),
  ).toHaveAttribute("aria-current", "page");
  await page.screenshot({ path: "e2e/screenshots/shell-ar.png", fullPage: true });
});

// Plan 07 Task 7: Portfolio, a project, its Cost, then another project through the trail's
// switcher lands on that project's Cost; the menu and the top bar are never remounted.
test("the switcher keeps the tool and the shell stays mounted", async ({ browser }) => {
  test.setTimeout(3 * 60_000);
  const { page } = await signInAs(browser, "ali", "/en/portfolio");
  const tag = Math.random().toString(36).slice(2, 8);
  const api = apiAs(page);
  const first = await api.post<{ id: string }>("/projects", {
    name: `Shell one ${tag}`,
    code: `S1-${tag}`,
    contract_role: "contractor",
  });
  const second = await api.post<{ id: string }>("/projects", {
    name: `Shell two ${tag}`,
    code: `S2-${tag}`,
    contract_role: "contractor",
  });

  await page.goto("/en/portfolio");
  const menu = page.getByRole("navigation", { name: "Main navigation" });
  await expect(menu.getByRole("link", { name: "Portfolio" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  // Mark the shell's nodes: a remount would drop the marks.
  await page.evaluate(() => {
    document.querySelector("nav[aria-label='Main navigation']")?.setAttribute("data-mark", "1");
    document.querySelector("[role=combobox]")?.closest("header")?.setAttribute("data-mark", "1");
  });

  const jump = page.getByRole("combobox", { name: "Jump to" });
  await page.keyboard.press("/");
  await expect(jump).toBeFocused();
  await jump.fill(`Shell one ${tag}`);
  await page.getByRole("option", { name: `Shell one ${tag}` }).click();
  await page.waitForURL(`**/en/projects/${first.id}/overview`);

  await menu.getByRole("link", { name: "Cost" }).click();
  await page.waitForURL(`**/en/projects/${first.id}/cost`);
  await expect(menu.getByRole("link", { name: "Cost" })).toHaveAttribute("aria-current", "page");

  const crumbs = page.getByRole("navigation", { name: "Breadcrumb" });
  await crumbs.getByRole("button", { name: `Shell one ${tag}` }).click();
  await page.getByRole("combobox", { name: "Filter projects" }).fill(`Shell two ${tag}`);
  await page.getByRole("option", { name: `Shell two ${tag}` }).click();
  await page.waitForURL(`**/en/projects/${second.id}/cost`);
  await expect(crumbs.getByText("Cost")).toHaveAttribute("aria-current", "page");

  await expect(page.locator("nav[aria-label='Main navigation'][data-mark='1']")).toHaveCount(1);
  await expect(page.locator("header[data-mark='1']")).toHaveCount(1);
  await page.screenshot({ path: "e2e/screenshots/shell-project.png", fullPage: true });
});

// Each screen's guide: open on a first visit, folded with "Got it", kept folded after a reload,
// and opened again from "How it works".
test("a screen's guide opens on a first visit and folds away", async ({ page }) => {
  await page.goto("/en/documents");
  await page.evaluate(() => localStorage.setItem("manara.guides.folded", "[]"));
  await page.reload();
  const guide = page.getByRole("region", { name: "How this screen helps you" });
  await expect(guide).toBeVisible();
  await expect(guide.getByRole("listitem")).toHaveCount(3);
  await page.screenshot({ path: "e2e/screenshots/guide-en.png", fullPage: true });

  await guide.getByRole("button", { name: "Got it" }).click();
  await expect(guide).toBeHidden();
  await page.reload();
  const show = page.getByRole("button", { name: "How it works" });
  await expect(show).toBeVisible();
  await expect(guide).toBeHidden();
  await show.click();
  await expect(guide).toBeVisible();
});
