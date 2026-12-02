import type { Page } from "@playwright/test";

import { apiAs, expect, test } from "./fixtures";

// Plan 07 Task 12: the speed check. 20 projects with schedule, cost and deadlines are seeded
// into the e2e tenant (`speed_fixtures.py`; CI and backend-in-docker.sh run it), the portal is
// warm (the shell has been open for a while) and these budgets must hold:
//
//   - the Portfolio table is visible within 1000 ms of clicking Portfolio,
//     and the Portfolio asks the Overview for exactly one thing;
//   - Cost -> Schedule inside one project shows its first content within 500 ms;
//   - GET /api/overview/portfolio/table answers within 300 ms.
//
// The budgets are not to be raised: when one fails, find the cause (backend/app/overview/api.py
// reads once per request; frontend/lib/cache.ts keeps what screens repeat). CI measures a
// production build (`pnpm start`); under `next dev` locally the timings are looser, as the dev
// server compiles on demand and does not prefetch links.

const PORTFOLIO_MS = 1000;
const TOOL_SWITCH_MS = 500;
const TABLE_API_MS = 300;
const PROJECTS = 20;

let overviewServed: boolean | null = null;

/**
 * Skips the spec, with the reason, when the backend that answers does not have the Overview
 * endpoints at all (a build older than Plan 07: it answers 404), so an old backend does not
 * look like a slow one.
 */
async function requireOverview(page: Page): Promise<void> {
  if (overviewServed === null) {
    await page.goto("/en/documents");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    try {
      await apiAs(page).get("/overview/portfolio/table");
      overviewServed = true;
    } catch (error) {
      if (!String(error).includes(" 404 ")) throw error;
      overviewServed = false;
    }
  }
  test.skip(
    !overviewServed,
    "GET /api/overview/portfolio/table answers 404: the running backend is older than the " +
      "Overview. Start a current backend (bash frontend/e2e/backend-in-docker.sh up) and rerun.",
  );
}

type ProjectView = { id: string; name: string };

/** The seeded project with the given number; the spec fails clearly when they are missing. */
async function speedProject(page: Page, n: number): Promise<ProjectView> {
  const list = await apiAs(page).get<ProjectView[]>("/projects");
  const seeded = list.filter((p) => p.name.startsWith("Speed check "));
  expect(
    seeded.length,
    "the 20 speed-check projects are missing: from backend/, run " +
      "`uv run python ../frontend/e2e/speed_fixtures.py`",
  ).toBeGreaterThanOrEqual(PROJECTS);
  const wanted = `Speed check ${String(n).padStart(2, "0")}`;
  const project = seeded.find((p) => p.name === wanted);
  if (!project) throw new Error(`${wanted} is missing`);
  return project;
}

/**
 * Waits until the page has asked the API for nothing for half a second (at most 15 s, then it
 * fails). Not Playwright's "networkidle": under `next dev` the dev server keeps connections
 * open, so that state never arrives on CI, and the API is what these budgets are about.
 */
async function settle(page: Page): Promise<void> {
  let inFlight = 0;
  let lastChange = Date.now();
  const isApi = (url: string) => url.includes("/api/");
  const started = (r: { url(): string }) => {
    if (!isApi(r.url())) return;
    inFlight += 1;
    lastChange = Date.now();
  };
  const ended = (r: { url(): string }) => {
    if (!isApi(r.url())) return;
    inFlight = Math.max(0, inFlight - 1);
    lastChange = Date.now();
  };
  page.on("request", started);
  page.on("requestfinished", ended);
  page.on("requestfailed", ended);
  try {
    await expect
      .poll(() => inFlight === 0 && Date.now() - lastChange >= 500, {
        timeout: 15_000,
        message: "the page kept asking the API for more than 15 s",
      })
      .toBe(true);
  } finally {
    page.off("request", started);
    page.off("requestfinished", ended);
    page.off("requestfailed", ended);
  }
}

/**
 * What "warm" means here: the routes about to be timed have each been visited once, so
 * `next dev` has compiled them (the first visit compiles a route on demand and would be
 * measured instead of the app), the shell, entitlements and project list are loaded, the API
 * has answered, and the page has stopped asking the API for anything. The timed interaction then starts from a quiet page.
 */
async function warm(page: Page, projectId?: string): Promise<void> {
  const routes = ["/en/portfolio"];
  if (projectId) {
    const base = `/en/projects/${encodeURIComponent(projectId)}`;
    routes.push(`${base}/cost`, `${base}/schedule`, `${base}/cost`); // end on the starting screen
  }
  for (const route of routes) {
    await page.goto(route);
    await expect(page.getByRole("heading", { level: 1 }).first()).toBeVisible();
    await settle(page);
  }
  await apiAs(page).get("/overview/portfolio/table");
  await page.goto("/en/documents"); // the starting point of the Portfolio click
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await settle(page);
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)] ?? Number.NaN;
}

test.describe("speed with 20 projects", () => {
  test("the portfolio table answers within 300 ms", async ({ page }) => {
    await requireOverview(page);
    await warm(page);
    const api = apiAs(page);
    const rows = await api.get<unknown[]>("/overview/portfolio/table");
    expect(rows.length).toBeGreaterThanOrEqual(PROJECTS);
    const timings: number[] = [];
    for (let i = 0; i < 3; i++) {
      const started = Date.now();
      await api.get("/overview/portfolio/table");
      timings.push(Date.now() - started);
    }
    expect(median(timings), `the three answers took ${timings.join(", ")} ms`).toBeLessThan(
      TABLE_API_MS,
    );
  });

  test("the Portfolio table is visible within 1 second of clicking Portfolio, with one Overview request", async ({
    page,
  }) => {
    await requireOverview(page);
    await warm(page);
    const overviewCalls: string[] = [];
    page.on("request", (request) => {
      if (request.url().includes("/api/overview/")) overviewCalls.push(request.url());
    });

    const started = Date.now();
    await page
      .getByRole("navigation", { name: "Main navigation" })
      .getByRole("link", { name: "Portfolio" })
      .click();
    // The charts above it carry screen-reader data tables of their own: take the projects table.
    const table = page.getByRole("table", { name: /^Projects with schedule, cost/ });
    await expect(table).toBeVisible({ timeout: PORTFOLIO_MS });
    const elapsed = Date.now() - started;
    expect(elapsed, `the table took ${elapsed} ms`).toBeLessThan(PORTFOLIO_MS);
    expect(await table.getByRole("row").count()).toBeGreaterThanOrEqual(PROJECTS + 1);

    // let anything slower than the table show itself before counting
    await settle(page);
    expect(overviewCalls, "the Portfolio makes one Overview request").toHaveLength(1);
    expect(overviewCalls[0]).toContain("/api/overview/portfolio/table");
  });

  test("Cost to Schedule inside one project shows its first content within 500 ms", async ({
    page,
  }) => {
    await requireOverview(page);
    await page.goto("/en/documents");
    // The portal renews an expired access token before it shows the screen; the API helper
    // reads the token from the page, so wait for the screen before calling the API.
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const project = await speedProject(page, 1);
    await warm(page, project.id);
    await page.goto(`/en/projects/${encodeURIComponent(project.id)}/cost`);
    await expect(page.getByRole("heading", { level: 1, name: "Cost" })).toBeVisible();
    await settle(page); // the starting screen has shown, the page is quiet

    const started = Date.now();
    await page
      .getByRole("navigation", { name: "Main navigation" })
      .getByRole("link", { name: "Schedule", exact: true })
      .click();
    await expect(page.getByRole("heading", { level: 1, name: "Schedule" })).toBeVisible({
      timeout: TOOL_SWITCH_MS,
    });
    const elapsed = Date.now() - started;
    expect(elapsed, `Schedule's first content took ${elapsed} ms`).toBeLessThan(TOOL_SWITCH_MS);
    await expect(page).toHaveURL(new RegExp(`/projects/${project.id}/schedule`));
  });
});
