import { randomUUID } from "node:crypto";

import type { Page, TestInfo } from "@playwright/test";

import { apiAs, expect, test } from "./fixtures";

// Arabic (right-to-left) layout checks on the main screens, as the design spec's testing section
// asks. Pixel comparisons would need baseline images made on the CI machine and break on every
// font or spacing change, so this checks what an Arabic reader would notice instead:
//   - the page is Arabic and right to left (<html lang="ar" dir="rtl">);
//   - nothing runs off the side (no sideways scrolling at a laptop width);
//   - the main menu sits on the right, the reading start;
//   - no English menu label slipped through.
// A full-page screenshot of every screen is attached to the report for a person to look over.

const TAG = randomUUID().slice(0, 8);

async function checkRtl(page: Page, testInfo: TestInfo, url: string) {
  await page.goto(url);
  await expect(page.locator("main")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("lang", "ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");

  const overflow = await page.evaluate(() => {
    const el = document.scrollingElement ?? document.documentElement;
    return el.scrollWidth - el.clientWidth;
  });
  expect(overflow, `${url} scrolls sideways by ${overflow}px`).toBeLessThanOrEqual(1);

  const menu = page.getByRole("navigation", { name: "التنقل الرئيسي" });
  if (await menu.isVisible()) {
    const box = await menu.boundingBox();
    const width = page.viewportSize()?.width ?? 1280;
    expect(box, "the main menu has a box").not.toBeNull();
    // the menu's middle is in the right half of the window
    expect(box!.x + box!.width / 2, `${url}: main menu on the right`).toBeGreaterThan(width / 2);
    await expect(menu, `${url}: English in the Arabic menu`).not.toContainText(
      /\b(Projects|Portfolio|Contracts|Notices|Settings)\b/,
    );
  }

  await testInfo.attach(`rtl ${url}`, {
    body: await page.screenshot({ fullPage: true }),
    contentType: "image/png",
  });
}

test("main screens are right to left in Arabic", async ({ page }, testInfo) => {
  test.setTimeout(4 * 60_000);
  await page.goto("/ar/projects");
  const project = await apiAs(page).post<{ id: string }>("/projects", {
    name: `RTL ${TAG}`,
    code: `RTL-${TAG}`,
    contract_role: "employer",
  });
  const projectId = project.id;

  const screens = [
    "/ar/projects",
    "/ar/portfolio",
    "/ar/documents",
    "/ar/notices",
    `/ar/projects/${projectId}/overview`,
    `/ar/projects/${projectId}/contract`,
    `/ar/projects/${projectId}/schedule`,
    `/ar/projects/${projectId}/cost`,
    `/ar/projects/${projectId}/tenders`,
    `/ar/projects/${projectId}/escrow`,
    `/ar/projects/${projectId}/escalation`,
    `/ar/projects/${projectId}/settings`,
  ];
  for (const url of screens) {
    await test.step(url, () => checkRtl(page, testInfo, url));
  }
});

test("the English screens stay left to right", async ({ page }) => {
  await page.goto("/en/projects");
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
  const menu = page.getByRole("navigation", { name: "Main navigation" });
  if (await menu.isVisible()) {
    const box = await menu.boundingBox();
    expect(box!.x + box!.width / 2).toBeLessThan((page.viewportSize()?.width ?? 1280) / 2);
  }
});
