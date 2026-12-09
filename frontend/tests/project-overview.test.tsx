import { render, screen, waitFor, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import ProjectLayout from "@/app/[locale]/(portal)/projects/[id]/layout";
import ProjectOverviewPage from "@/app/[locale]/(portal)/projects/[id]/overview/page";
import { PmoProjectContext, type PmoProjectState } from "@/components/pmo/usePmoProject";
import { ApiError } from "@/lib/api";
import { overviewApi, type ProjectOverview, type Unavailable } from "@/lib/overview-api";
import { pmoApi, type EarnedValue, type PmoProjectView } from "@/lib/pmo-api";
import { statusSummaryApi } from "@/lib/status-summary-api";
import { pushRecent } from "@/lib/recent-projects";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, VIEWER, withEntitlements } from "./helpers/entitlements";
import { SCHEDULE_CASES } from "./helpers/schedule-cases";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/overview",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));
vi.mock("@/lib/recent-projects", () => ({ pushRecent: vi.fn() }));

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

const NL: Unavailable = { unavailable: "not_licensed" };
const NP: Unavailable = { unavailable: "not_permitted" };

const EV: EarnedValue = {
  shown: true,
  reason: null,
  data_date: "2026-11-01T08:00:00",
  pv: "500000.0000",
  ev: "470000.0000",
  ac: "460000.0000",
  spi: "0.91",
  cpi: "0.98",
  cpi_reason: null,
  elements_counted: 4,
  elements_left_out: 0,
  not_in_baseline: 0,
  bac: "2000000.0000",
  bac_source: "erp_budget",
  activities_left_out: 0,
  lines_left_out: {},
};

const overview = (over: Partial<ProjectOverview> = {}): ProjectOverview => ({
  project_id: "p1",
  name: "Tower A",
  contract_role: "employer",
  as_of: "2026-11-27",
  finish_trend: [
    { data_date: "2026-09-01T08:00:00", finish: "2027-01-10T17:00:00" },
    { data_date: "2026-10-01T08:00:00", finish: "2027-02-24T17:00:00" },
  ],
  baseline_finish: "2027-01-10T17:00:00",
  earned_value: EV,
  cost: {
    currency: "SAR",
    totals: {
      budget: "2000000.0000",
      committed: "1500000.0000",
      actual: "460000.0000",
      supplier_invoiced: "300000.0000",
      billed: "0",
      received: "0",
    },
    left_out: {},
    as_of: { budget: "2026-11-01", commitment: null },
  },
  deadlines: { overdue: 0, d7: 1, d14: 1, d30: 3 },
  watching: { running: 1, received: 2, late: 0 },
  correspondence: { awaiting_reply: 2, overdue: 0 },
  change_records: {
    by_status: [{ status: "Pending", count: 3 }],
    approved: 0,
    value: [],
  },
  data_health: [
    { source: "p6_xer", last_import_at: "2026-11-20T12:00:00Z", skipped: 0 },
    { source: "erp", last_import_at: "2026-11-24T12:00:00Z", skipped: 4 },
  ],
  links: { proposed: 7, confirmed: 20 },
  ...over,
});

const PROJECT: PmoProjectView = {
  id: "p1",
  name: "Tower A",
  code: "TA-01",
  contract_role: "employer",
  created_at: "2026-01-01T00:00:00Z",
};

function renderPage(
  view: ProjectOverview,
  {
    locale = "en",
    ent = entitlements(),
    project = PROJECT,
  }: {
    locale?: "en" | "ar";
    ent?: ReturnType<typeof entitlements>;
    project?: PmoProjectView | null;
  } = {},
) {
  vi.spyOn(overviewApi, "getProjectOverview").mockResolvedValue(view);
  vi.spyOn(statusSummaryApi, "list").mockResolvedValue([]);
  const state: PmoProjectState = { project, setProject: () => {}, error: null };
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(
        <PmoProjectContext.Provider value={state}>
          <ProjectOverviewPage params={params({ id: view.project_id })} />
        </PmoProjectContext.Provider>,
        ent,
      )}
    </NextIntlClientProvider>,
  );
}

const hero = async () => (await screen.findByRole("heading", { level: 1 })).closest("section")!;
const figure = (hero: HTMLElement, label: string) =>
  within(hero).getByText(label).nextElementSibling?.textContent;
const tileFor = (name: string) => screen.getByRole("link", { name: new RegExp(`^${name}`) });
const tileFigure = (name: string) =>
  within(tileFor(name)).queryByTestId("tile-figure")?.textContent ?? null;

afterEach(() => vi.restoreAllMocks());

describe("project overview: the hero", () => {
  it("shows the name, the role, the schedule status and the four figures", async () => {
    renderPage(overview());
    const h = await hero();
    expect(within(h).getByRole("heading", { level: 1 })).toHaveTextContent("Tower A");
    expect(within(h).getByText("Developer")).toBeInTheDocument();
    expect(within(h).getByText("45 days late")).toBeInTheDocument();
    expect(h).toHaveTextContent("TA-01");
    expect(figure(h, "Schedule (SPI)")).toBe("0.91");
    expect(figure(h, "Cost (CPI)")).toBe("0.98");
    expect(figure(h, "Other side’s notices")).toBe("2");
    // 0 overdue + 3 due in 30 days, 2 letters to answer, 3 change records not approved
    expect(figure(h, "Waiting on you")).toBe("8");
  });

  it("says on time when the finish is not past the baseline, and nothing when unknown", async () => {
    const healthy = { ...EV, spi: "1.02" };
    const { unmount } = renderPage(
      overview({ baseline_finish: "2027-03-01T17:00:00", earned_value: healthy }),
    );
    const onTime = within(await hero()).getByText("on time");
    // the pill capitalises its first letter (the message stays lower case for the table)
    expect(onTime.className).toContain("first-letter:uppercase");
    unmount();
    renderPage(
      overview({
        finish_trend: [{ data_date: "2026-09-01", finish: "2027-02-24T17:00:00" }],
        earned_value: healthy,
      }),
    );
    await hero();
    expect(screen.queryByTestId("schedule-status")).toBeNull();
    expect(screen.queryByText("on time")).toBeNull();
    expect(screen.queryByText(/days? late/)).toBeNull();
  });

  it.each(SCHEDULE_CASES)(
    "words and tints the schedule as the portfolio does: $name",
    async (c) => {
      const baseline = "2027-01-10T17:00:00";
      const plus = (days: number) =>
        new Date(Date.parse(`${baseline}Z`) + days * 86_400_000).toISOString().slice(0, 19);
      const finish_trend = !c.hasSchedule
        ? []
        : c.daysLate === null
          ? [{ data_date: "2026-09-01T08:00:00", finish: baseline }]
          : [
              { data_date: "2026-09-01T08:00:00", finish: baseline },
              { data_date: "2026-10-01T08:00:00", finish: plus(c.daysLate) },
            ];
      renderPage(
        overview({
          finish_trend,
          baseline_finish: c.hasSchedule ? baseline : null,
          earned_value: { ...EV, spi: c.spi },
        }),
      );
      const h = await hero();
      const pill = within(h).queryByTestId("schedule-status");
      if (c.tint) {
        expect(pill).toHaveTextContent(c.words);
        expect(pill!.className).toContain(c.tint);
      } else {
        expect(pill).toBeNull();
      }
      const tile = c.spi === null ? c.words : `SPI ${c.spi} · ${c.words}`;
      expect(tileFigure("Schedule")).toBe(tile);
      if (c.spi !== null && Number(c.spi) < 0.95) {
        expect(document.body).not.toHaveTextContent(/on time|On schedule/);
      }
    },
  );

  it("names the role in the tag: developer, PMC, contractor", async () => {
    for (const [role, tag] of [
      ["employer_agent", "PMC"],
      ["contractor", "Contractor"],
    ] as const) {
      const { unmount } = renderPage(overview({ contract_role: role }));
      const h = await hero();
      expect(within(h).getByText(tag)).toBeInTheDocument();
      unmount();
    }
  });

  it("shows a dash, never 0, for an index the project does not have yet", async () => {
    renderPage(overview({ earned_value: { ...EV, spi: null, cpi: null } }));
    const h = await hero();
    expect(figure(h, "Schedule (SPI)")).toBe("–");
    expect(figure(h, "Cost (CPI)")).toBe("–");
  });

  it("gives a viewer no CPI, and leaves out every figure whose block is not available", async () => {
    const { unmount } = renderPage(
      overview({
        cost: NP,
        earned_value: { ...EV, cpi: null, ac: null, ev: null, pv: null, bac: null },
      }),
    );
    const h = await hero();
    expect(within(h).queryByText("Cost (CPI)")).toBeNull();
    expect(figure(h, "Schedule (SPI)")).toBe("0.91");
    unmount();
    renderPage(
      overview({
        finish_trend: NL,
        baseline_finish: NL,
        earned_value: NL,
        cost: NL,
        deadlines: NL,
        watching: NL,
        correspondence: NL,
        change_records: NL,
        data_health: NL,
        links: NL,
      }),
    );
    const bare = await hero();
    for (const label of [
      "Schedule (SPI)",
      "Cost (CPI)",
      "Other side’s notices",
      "Waiting on you",
    ]) {
      expect(within(bare).queryByText(label)).toBeNull();
    }
    expect(bare.textContent).not.toMatch(/NaN|undefined/);
  });

  it("keeps a 120-character Arabic name in two lines at most, with the full name as its title", async () => {
    const name = Array.from({ length: 24 }, (_, i) => `مشروع${i}`)
      .join(" ")
      .slice(0, 120);
    expect(name.length).toBe(120);
    const { container } = renderPage(overview({ name }), { locale: "ar" });
    container.ownerDocument.documentElement.dir = "rtl";
    const h1 = await screen.findByRole("heading", { level: 1 });
    expect(h1).toHaveAttribute("title", name);
    expect(h1).toHaveClass("line-clamp-2");
    expect(h1).toHaveTextContent(name);
    container.ownerDocument.documentElement.dir = "";
  });
});

describe("project overview: the tiles", () => {
  it("shows three groups in order, each tile linking to its tool", async () => {
    renderPage(overview());
    await hero();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Project controls",
      "Contract and letters",
      "Data and settings",
      "Status summaries",
      "Details",
    ]);
    const group = (title: string) =>
      screen.getByRole("heading", { name: title }).closest("section")!;
    const links = (title: string) =>
      within(group(title))
        .getAllByRole("link")
        .map((a) => [a.querySelector("span.font-display")?.textContent, a.getAttribute("href")]);
    expect(links("Project controls")).toEqual([
      ["Schedule", "/projects/p1/schedule"],
      ["Cost", "/projects/p1/cost"],
      ["Change records", "/projects/p1/change-records"],
    ]);
    expect(links("Contract and letters")).toEqual([
      ["Contract & letters", "/projects/p1/contract"],
      ["Correspondence", "/projects/p1/correspondence"],
      ["Deadlines", "/projects/p1/deadlines"],
    ]);
    expect(links("Data and settings")).toEqual([
      ["Imports", "/projects/p1/imports"],
      ["Settings", "/projects/p1/settings"],
    ]);
    // Overview is not a tile
    expect(screen.queryByRole("link", { name: /^Overview/ })).toBeNull();
  });

  it("writes each tile's figure from the response", async () => {
    renderPage(overview());
    await hero();
    expect(tileFigure("Schedule")).toBe("SPI 0.91 · 45 days late");
    expect(tileFigure("Cost")).toBe("CPI 0.98");
    expect(tileFigure("Change records")).toBe("3 open");
    expect(tileFigure("Correspondence")).toBe("2 waiting for a reply");
    expect(tileFigure("Deadlines")).toBe("1 due in 7 days");
    expect(tileFigure("Imports")).toBe("Last import 24 November");
    expect(tileFigure("Settings")).toBe("Role: Developer");
    // the endpoint has no document count
    expect(tileFigure("Contract & letters")).toBeNull();
  });

  it("writes the figures in Arabic with Latin digits", async () => {
    renderPage(overview(), { locale: "ar" });
    await screen.findByRole("heading", { level: 1 });
    const fig = (name: string) =>
      within(screen.getByRole("link", { name: new RegExp(`^${name}`) })).getByTestId("tile-figure")
        .textContent;
    expect(fig(ar.nav.tools.schedule)).toBe("SPI 0.91 · متأخر 45 يومًا");
    expect(fig(ar.nav.tools.imports)).toMatch(/^آخر استيراد 24 نوفمبر$/);
  });

  it("says what is missing on a tile whose module has no data yet", async () => {
    renderPage(
      overview({
        finish_trend: [],
        baseline_finish: null,
        earned_value: { ...EV, spi: null, cpi: null },
        cost: {
          currency: null,
          totals: {
            budget: "0",
            committed: "0",
            actual: "0",
            supplier_invoiced: "0",
            billed: "0",
            received: "0",
          },
          left_out: {},
          as_of: { budget: null, commitment: null },
        },
        change_records: { by_status: [], approved: 0, value: [] },
        correspondence: { awaiting_reply: 0, overdue: 0 },
        deadlines: { overdue: 0, d7: 0, d14: 0, d30: 0 },
        data_health: [],
      }),
    );
    await hero();
    expect(tileFigure("Schedule")).toBe("No schedule imported");
    expect(tileFigure("Cost")).toBe("No cost data");
    expect(tileFigure("Change records")).toBe("No change records");
    expect(tileFigure("Correspondence")).toBe("Nothing waiting");
    expect(tileFigure("Deadlines")).toBe("Nothing due in 30 days");
    expect(tileFigure("Imports")).toBe("Nothing imported yet");
  });

  it("gives a viewer's Cost tile no figure", async () => {
    renderPage(overview({ cost: NP, earned_value: { ...EV, cpi: null } }));
    await hero();
    expect(tileFor("Cost")).toBeInTheDocument();
    expect(tileFigure("Cost")).toBeNull();
  });

  it("shows a notices-only company the Contract & letters and Deadlines tiles under one heading", async () => {
    renderPage(
      overview({
        finish_trend: NL,
        baseline_finish: NL,
        earned_value: NL,
        cost: NL,
        correspondence: NL,
        change_records: NL,
        data_health: NL,
        links: NL,
      }),
      { ent: entitlements({}, { pmo: { licensed: false, readable: false } }) },
    );
    await hero();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Contract and letters",
      "Status summaries",
      "Details",
    ]);
    // the tool tiles, not the Details tiles' "View …" links
    const tiles = screen
      .getAllByRole("link")
      .filter((a) => a.dataset.testid !== "tile-link")
      .filter(
        (a) =>
          a.querySelector("[data-testid=tile-figure]") ||
          a.getAttribute("href")?.startsWith("/projects/p1/"),
      )
      .map((a) => a.getAttribute("href"));
    expect(tiles).toEqual(["/projects/p1/contract", "/projects/p1/deadlines"]);
    // the details hold no pmo block and say nothing of the licence
    const details = screen.getByRole("heading", { name: "Details" }).closest("section")!;
    expect(
      within(details)
        .getAllByTestId("overview-tile")
        .map((t) => t.dataset.tile),
    ).toEqual(["deadlines", "watching"]);
    expect(within(details).queryByTestId("finish-trend")).toBeNull();
    expect(within(details).queryByTestId("earned-value")).toBeNull();
    expect(screen.queryByText("Not in your licence")).toBeNull();
  });
});

describe("project overview: the details", () => {
  it("keeps the dashboard blocks below the tiles with their figures", async () => {
    renderPage(overview());
    await hero();
    const details = screen.getByRole("heading", { name: "Details" }).closest("section")!;
    expect(within(details).getByTestId("finish-trend")).toBeInTheDocument();
    expect(within(details).getAllByTestId("trend-point")).toHaveLength(2);
    expect(within(details).getByTestId("ev-spi")).toHaveTextContent("0.91");
    expect(within(details).getAllByTestId("source-row")).toHaveLength(2);
    expect(within(details).getByTestId("count-proposed")).toHaveTextContent("7");
    expect(within(details).getByTestId("count-confirmed")).toHaveTextContent("20");
    // the tiles come first
    const tile = tileFor("Schedule");
    expect(tile.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("gives a viewer SPI alone in the details: no money, CPI, BAC or cost block", async () => {
    renderPage(
      overview({
        cost: NP,
        earned_value: {
          ...EV,
          pv: null,
          ev: null,
          ac: null,
          cpi: null,
          cpi_reason: null,
          bac: null,
          bac_source: null,
          lines_left_out: {},
        },
      }),
    );
    await hero();
    const details = screen.getByRole("heading", { name: "Details" }).closest("section")!;
    expect(within(details).getByTestId("ev-spi")).toHaveTextContent("0.91");
    for (const id of ["ev-pv", "ev-ev", "ev-ac", "ev-cpi", "ev-bac", "cost-budget"]) {
      expect(within(details).queryByTestId(id)).toBeNull();
    }
    expect(
      within(details)
        .getAllByTestId("overview-tile")
        .map((t) => t.dataset.tile),
    ).not.toContain("cost");
    expect(screen.queryByText("Not in your licence")).toBeNull();
  });

  it("gives a viewer no link to the Cost screen anywhere, and no money even if one came", async () => {
    // what the API sends a viewer: no cost block, earned value without its money
    renderPage(
      overview({
        cost: NP,
        earned_value: {
          ...EV,
          pv: null,
          ev: null,
          ac: null,
          cpi: null,
          cpi_reason: null,
          bac: null,
          bac_source: null,
          lines_left_out: {},
        },
      }),
      { ent: VIEWER },
    );
    const h = await hero();
    expect(within(h).queryByText("Cost (CPI)")).toBeNull();
    expect(figure(h, "Schedule (SPI)")).toBe("0.91");
    const hrefs = screen.getAllByRole("link").map((a) => a.getAttribute("href") ?? "");
    expect(hrefs.filter((href) => href.includes("/cost"))).toEqual([]);
    expect(hrefs).toContain("/projects/p1/schedule");
    expect(screen.queryByRole("link", { name: /^Cost/ })).toBeNull();
    const details = screen.getByRole("heading", { name: "Details" }).closest("section")!;
    expect(within(details).getByTestId("ev-spi")).toHaveTextContent("0.91");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("shows a viewer no earned-value money even when a full block arrives", async () => {
    renderPage(overview(), { ent: VIEWER });
    await hero();
    const details = screen.getByRole("heading", { name: "Details" }).closest("section")!;
    expect(within(details).getByTestId("ev-spi")).toHaveTextContent("0.91");
    for (const id of ["ev-pv", "ev-ev", "ev-ac", "ev-cpi", "ev-bac", "cost-budget"]) {
      expect(within(details).queryByTestId(id)).toBeNull();
    }
    expect(
      screen.queryAllByRole("link").filter((a) => a.getAttribute("href")?.includes("/cost")),
    ).toEqual([]);
  });

  it("has exactly one <h1>", async () => {
    renderPage(overview());
    await hero();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});

describe("project overview: loading and failing", () => {
  it("shows a skeleton while the overview loads, and asks once", async () => {
    const get = vi.spyOn(overviewApi, "getProjectOverview").mockReturnValue(new Promise(() => {}));
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        {withEntitlements(<ProjectOverviewPage params={params({ id: "p1" })} />)}
      </NextIntlClientProvider>,
    );
    expect(screen.getByTestId("overview-skeleton")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1 })).toBeNull();
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("shows the page's error notice under a title when the call fails", async () => {
    vi.spyOn(overviewApi, "getProjectOverview").mockRejectedValue(new ApiError(403, "forbidden"));
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        {withEntitlements(<ProjectOverviewPage params={params({ id: "p1" })} />)}
      </NextIntlClientProvider>,
    );
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.queryByTestId("overview-skeleton")).toBeNull();
  });
});

describe("project layout", () => {
  function renderLayout(id: string) {
    return render(
      <NextIntlClientProvider locale="en" messages={en}>
        {withEntitlements(
          <ProjectLayout params={params({ id })}>
            <p>the tool</p>
          </ProjectLayout>,
        )}
      </NextIntlClientProvider>,
    );
  }

  it("has no header, back link or tabs, and notes the project as recent once", async () => {
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([PROJECT]);
    renderLayout("p1");
    await waitFor(() => expect(pushRecent).toHaveBeenCalledWith("p1"));
    expect(pushRecent).toHaveBeenCalledTimes(1);
    expect(screen.getByText("the tool")).toBeInTheDocument();
    expect(screen.queryByRole("heading")).toBeNull();
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("does not note a project that is not in the list, and says so", async () => {
    vi.mocked(pushRecent).mockClear();
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([PROJECT]);
    renderLayout("nope");
    expect(await screen.findByText(en.pmo.notFound)).toBeVisible();
    expect(pushRecent).not.toHaveBeenCalled();
    expect(screen.queryByText("the tool")).toBeNull();
  });
});
