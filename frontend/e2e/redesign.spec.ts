import { apiAs, expect, signInAs, test } from "./fixtures";

// Plan 07 Task 5: every project tool lives under /[locale]/projects/[id]/<tool>, and the old
// addresses redirect there for good, keeping the locale and the query.

test("old addresses redirect", async ({ browser }) => {
  test.setTimeout(3 * 60_000);
  const ali = await signInAs(browser, "ali");
  const { page } = ali;
  const tag = Math.random().toString(36).slice(2, 8);
  const project = await apiAs(page).post<{ id: string }>("/projects", {
    name: `Redirect ${tag}`,
    code: `RD-${tag}`,
    contract_role: "contractor",
  });
  const id = project.id;

  // [visited, address it ends at: path and query]
  const cases: [from: string, to: string][] = [
    [`/en/pmo/${id}/cost?from=mail`, `/en/projects/${id}/cost?from=mail`],
    [`/ar/pmo/${id}/links`, `/ar/projects/${id}/imports?tab=links`],
    [`/en/pmo/${id}`, `/en/projects/${id}/overview`],
    [`/en/overview`, `/en/portfolio`],
    [`/en/pmo`, `/en/projects`],
    [`/en/projects/${id}/letters`, `/en/projects/${id}/contract?tab=letters`],
    [`/en/projects/${id}`, `/en/projects/${id}/overview`],
    [`/en/projects/${id}?x=1`, `/en/projects/${id}/overview?x=1`],
    // without a locale: the redirect first, then the middleware adds the locale
    [`/pmo/${id}/cost?from=mail`, `/en/projects/${id}/cost?from=mail`],
  ];
  for (const [from, to] of cases) {
    await page.goto(from);
    await expect(page, from).toHaveURL((url) => url.pathname + url.search === to);
  }
  await ali.context.close();
});

// A contractor's project: an employer's (the default for new projects) adds a fourth, "Claims".
test("contract screen has three tabs", async ({ browser }) => {
  const ali = await signInAs(browser, "ali");
  const { page } = ali;
  const tag = Math.random().toString(36).slice(2, 8);
  const project = await apiAs(page).post<{ id: string }>("/projects", {
    name: `Tabs ${tag}`,
    code: `TB-${tag}`,
    contract_role: "contractor",
  });
  await page.goto(`/en/projects/${project.id}/contract`);
  const nav = page.getByRole("navigation", { name: "Contract screens" });
  const tabs = nav.getByRole("link");
  await expect(tabs).toHaveText(["Documents", "Register", "Letters"]);
  await expect(nav.getByRole("link", { name: "Documents", exact: true })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await nav.getByRole("link", { name: "Register", exact: true }).click();
  await expect(page).toHaveURL(/tab=register/);
  await expect(nav.getByRole("link", { name: "Register", exact: true })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await ali.context.close();
});
