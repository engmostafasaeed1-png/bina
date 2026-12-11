import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import HomeGate from "@/app/[locale]/(portal)/HomeGate";
import ModulesGate from "@/app/[locale]/(portal)/modules/ModulesGate";
import PortfolioPage from "@/app/[locale]/(portal)/portfolio/page";
import { ProjectsProvider } from "@/components/shell/useProjects";
import { ApiError } from "@/lib/api";
import { clearCache } from "@/lib/cache";
import { overviewApi, type PortfolioRow, type Unavailable } from "@/lib/overview-api";
import { pmoApi, type PmoProjectView } from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";
import { SCHEDULE_CASES } from "./helpers/schedule-cases";

const nav = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  profile: { name: "Mostafa Salem" } as unknown,
}));

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/",
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
}));
vi.mock("@/lib/auth", () => ({
  getProfile: vi.fn(async () => nav.profile),
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));
vi.mock("@/app/[locale]/(portal)/notices/page", () => ({
  default: () => <p>deadlines-page</p>,
}));

const DOT = "·";
const NL: Unavailable = { unavailable: "not_licensed" };
const NP: Unavailable = { unavailable: "not_permitted" };

const waiting = (over: Partial<PortfolioRow["waiting"]> = {}) => ({
  deadlines: 0,
  mail: 0,
  change_records: 0,
  deadlines_week: 0,
  next_due: null,
  ...over,
});

const row = (over: Partial<PortfolioRow> = {}): PortfolioRow => ({
  project_id: "p0",
  name: "Project",
  code: "P0",
  contract_role: "employer",
  spi: "1.02",
  cpi: "1.00",
  days_late: 0,
  has_schedule: true,
  theirs_received: 0,
  waiting: waiting(),
  ...over,
});

// Today in these tests is Friday 27 November 2026, 09:00.
const ROWS: PortfolioRow[] = [
  row({
    project_id: "pA",
    name: "Tower A",
    contract_role: "employer",
    spi: "0.91",
    cpi: "1.00",
    days_late: 45,
    theirs_received: 2,
    waiting: waiting({ deadlines: 1, next_due: "2026-11-30" }),
  }),
  row({
    project_id: "pB",
    name: "Mall extension",
    contract_role: "employer_agent",
    spi: "0.88",
    cpi: "1.01",
    days_late: 30,
    theirs_received: 1,
    waiting: waiting({ change_records: 1, next_due: "2026-12-06" }),
  }),
  row({
    project_id: "pC",
    name: "Villas Phase 2",
    contract_role: "contractor",
    spi: "0.98",
    cpi: "0.94",
    days_late: 0,
    waiting: waiting({ mail: 2, next_due: "2026-11-25" }),
  }),
  row({ project_id: "pD", name: "School block C", spi: "1.02", cpi: "1.00" }),
];

function renderPage(rows: PortfolioRow[] | Error, locale: "en" | "ar" = "en", query = "") {
  window.history.replaceState(null, "", `/portfolio${query}`);
  const get = vi
    .spyOn(overviewApi, "getPortfolioTable")
    .mockImplementation(() =>
      rows instanceof Error ? Promise.reject(rows) : Promise.resolve(rows),
    );
  const list = vi.spyOn(pmoApi, "listProjects").mockResolvedValue([]);
  const view = render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      <SearchParamsContext.Provider value={new URLSearchParams(query) as never}>
        {withEntitlements(<PortfolioPage />)}
      </SearchParamsContext.Provider>
    </NextIntlClientProvider>,
  );
  return { get, list, ...view };
}

const table = () => screen.getByRole("table");
const bodyRows = () => within(table()).getAllByRole("row").slice(1);
const names = () =>
  bodyRows().map((r) => within(r).getAllByRole("link")[0].querySelector("[dir=auto]")?.textContent);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 10, 27, 9, 0, 0));
  nav.profile = { name: "Mostafa Salem" };
});

afterEach(() => {
  window.history.replaceState(null, "", "/");
  vi.useRealTimers();
  vi.restoreAllMocks();
  nav.push.mockClear();
});

describe("Portfolio header", () => {
  it("greets by first name with the date in both calendars and the project count", async () => {
    renderPage(ROWS);
    await waitFor(() =>
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Good morning, Mostafa"),
    );
    const sub = await screen.findByText(/4 projects/);
    expect(sub).toHaveTextContent(
      `Friday 27 November ${DOT} 17 Jumada al-Akhirah ${DOT} 4 projects`,
    );
  });

  it("says afternoon and evening by the local hour, and greets without a name", async () => {
    nav.profile = { name: null };
    vi.setSystemTime(new Date(2026, 10, 27, 14, 0, 0));
    const first = renderPage(ROWS);
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(/^Good afternoon$/);
    first.unmount();
    vi.setSystemTime(new Date(2026, 10, 27, 18, 0, 0));
    renderPage(ROWS);
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(/^Good evening$/);
  });

  it("switches to All projects from the segmented control", async () => {
    renderPage(ROWS);
    const portfolio = await screen.findByRole("tab", { name: "Portfolio" });
    expect(portfolio).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("button", { name: /export/i })).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "All projects" }));
    expect(nav.push).toHaveBeenCalledWith("/projects");
  });
});

describe("Portfolio KPI cards", () => {
  it("shows projects, behind schedule, over budget and waiting from the rows", async () => {
    renderPage(ROWS);
    const group = await screen.findByRole("group", { name: en.portfolio.kpi.label });
    const card = (label: string) => within(group).getByRole("button", { name: new RegExp(label) });
    expect(card("Projects")).toHaveTextContent("4");
    expect(card("Projects")).toHaveTextContent(`3 as developer ${DOT} 1 as contractor`);
    expect(card("Behind schedule")).toHaveTextContent("2");
    expect(card("Behind schedule")).toHaveTextContent(`Tower A ${DOT} Mall extension`);
    expect(card("Over budget")).toHaveTextContent("1");
    expect(card("Over budget")).toHaveTextContent("Villas Phase 2");
    // 1 deadline + 1 change record + 2 letters; one project is overdue
    const waitingCard = within(group).getByText("Waiting on you").closest("div")!.parentElement!;
    expect(waitingCard).toHaveTextContent("4");
    expect(waitingCard).toHaveTextContent("1 overdue");
    expect(within(group).getAllByRole("button")).toHaveLength(4);
  });

  it("names two projects then +N more", async () => {
    renderPage([...ROWS, row({ project_id: "pE", name: "Bridge", days_late: 3 })]);
    const group = await screen.findByRole("group", { name: en.portfolio.kpi.label });
    expect(within(group).getByRole("button", { name: /Behind schedule/ })).toHaveTextContent(
      `Tower A ${DOT} Mall extension ${DOT} +1 more`,
    );
  });

  it("a viewer has four cards and no cost column", async () => {
    renderPage(ROWS.map((r) => ({ ...r, cpi: NP })));
    const group = await screen.findByRole("group", { name: en.portfolio.kpi.label });
    expect(within(group).queryByText("Over budget")).toBeNull();
    expect(within(group).getByText("Projects")).toBeInTheDocument();
    expect(within(group).getByText("Behind schedule")).toBeInTheDocument();
    expect(within(group).getByText("Waiting on you")).toBeInTheDocument();
    expect(within(table()).queryByRole("columnheader", { name: /Cost/ })).toBeNull();
    expect(within(table()).getByRole("columnheader", { name: /Schedule/ })).toBeInTheDocument();
    expect(group.children).toHaveLength(4);
    expect(screen.queryByTestId("attention-over")).toBeNull();
    expect(screen.queryByText(/CPI|over budget/i)).toBeNull();
    expect(screen.queryByText(/0\.94/)).toBeNull();
  });

  it("a notices-only company has no schedule or cost column and no schedule or cost card", async () => {
    renderPage(ROWS.map((r) => ({ ...r, spi: NL, cpi: NL, days_late: NL })));
    const group = await screen.findByRole("group", { name: en.portfolio.kpi.label });
    expect(within(group).queryByText("Behind schedule")).toBeNull();
    expect(within(group).queryByText("Over budget")).toBeNull();
    const headers = within(table())
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    expect(headers).toEqual(["Project", "Other side’s notices", "Waiting on you"]);
  });
});

describe("Portfolio table", () => {
  it("links each project to its overview and tags the role", async () => {
    renderPage(ROWS);
    await screen.findByRole("table");
    expect(within(table()).getByRole("link", { name: "Tower A" })).toHaveAttribute(
      "href",
      "/projects/pA/overview",
    );
    const roleOf = (name: string) =>
      within(bodyRows().find((r) => within(r).queryByRole("link", { name }))!).getByText(
        /^(Developer|PMC|Contractor)$/,
      ).textContent;
    expect(roleOf("Tower A")).toBe("Developer");
    expect(roleOf("Mall extension")).toBe("PMC");
    expect(roleOf("Villas Phase 2")).toBe("Contractor");
    // rows keep the API order
    expect(names()).toEqual(["Tower A", "Mall extension", "Villas Phase 2", "School block C"]);
  });

  it("shows a late pill, an over-budget pill, and No schedule imported instead of 0", async () => {
    renderPage([
      ...ROWS,
      row({
        project_id: "pN",
        name: "Licensed, nothing yet",
        spi: null,
        cpi: null,
        days_late: null,
        has_schedule: false,
      }),
    ]);
    await screen.findByRole("table");
    expect(within(table()).getByText(`0.91 ${DOT} 45 days late`)).toBeInTheDocument();
    expect(within(table()).getByText(`0.94 ${DOT} over budget`)).toBeInTheDocument();
    expect(within(table()).getByText(`1.02 ${DOT} on time`)).toBeInTheDocument();
    const empty = bodyRows().find((r) => within(r).queryByText("Licensed, nothing yet"))!;
    expect(within(empty).getByText("No schedule imported")).toBeInTheDocument();
    expect(within(empty).getByText("No cost data")).toBeInTheDocument();
    expect(empty.textContent).not.toMatch(/\b0(\.0+)?\b/);
    expect(empty.textContent).not.toContain("NaN");
  });

  it("tints and words the schedule cell by days late and index", async () => {
    renderPage([
      row({ project_id: "s1", name: "S1", spi: "0.80", days_late: null }),
      row({ project_id: "s2", name: "S2", spi: "0.97", days_late: -3 }),
      row({ project_id: "s3", name: "S3", spi: "1.02", days_late: 0 }),
      row({ project_id: "s4", name: "S4", spi: "1.02", days_late: null }),
    ]);
    await screen.findByRole("table");
    const pill = (text: string) => within(table()).getByText(text);
    expect(pill(`0.80 ${DOT} behind plan`).className).toContain("bg-tint-red");
    expect(pill(`0.97 ${DOT} slightly behind plan`).className).toContain("bg-tint-amber");
    expect(pill(`1.02 ${DOT} on time`).className).toContain("bg-tint-green");
    expect(within(table()).getByText("1.02")).toBeInTheDocument();
  });

  it.each(SCHEDULE_CASES)(
    "words and tints the schedule as the project overview does: $name",
    async (c) => {
      renderPage([
        row({
          project_id: "c",
          name: "Case",
          spi: c.spi,
          days_late: c.daysLate,
          has_schedule: c.hasSchedule,
        }),
      ]);
      await screen.findByRole("table");
      const text = c.spi === null ? c.words : `${Number(c.spi).toFixed(2)} ${DOT} ${c.words}`;
      const status = within(table()).getByText(text);
      if (c.tint) expect(status.className).toContain(c.tint);
      else expect(status.className).not.toMatch(/bg-tint-/);
      // a red index is never on time
      if (c.spi !== null && Number(c.spi) < 0.95) expect(table()).not.toHaveTextContent(/on time/);
    },
  );

  it("counts a late project with no index as behind, and lists it as needing attention", async () => {
    const user = userEvent.setup({ advanceTimers: () => {} });
    renderPage([
      row({ project_id: "late", name: "Late", spi: null, days_late: 12 }),
      row({ project_id: "fine", name: "Fine" }),
    ]);
    await screen.findByRole("table");
    expect(within(table()).getByText("12 days late").className).toContain("bg-tint-red");
    expect(within(table()).queryByText("No schedule imported")).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Needs attention" }));
    expect(names()).toEqual(["Late"]);
  });

  it("says what is waiting in words, or Nothing", async () => {
    renderPage(ROWS);
    await screen.findByRole("table");
    const of = (name: string) => bodyRows().find((r) => within(r).queryByRole("link", { name }))!;
    expect(of("Tower A")).toHaveTextContent("1 deadline");
    expect(of("Mall extension")).toHaveTextContent("1 change record to review");
    expect(of("Villas Phase 2")).toHaveTextContent("2 letters to answer");
    expect(of("School block C")).toHaveTextContent("Nothing");
  });

  it("choosing Behind schedule filters the table, choosing Projects clears it", async () => {
    renderPage(ROWS);
    await screen.findByRole("table");
    const behind = screen.getByRole("button", { name: /Behind schedule/ });
    await userEvent.click(behind);
    expect(behind).toHaveAttribute("aria-pressed", "true");
    expect(names()).toEqual(["Tower A", "Mall extension"]);
    await userEvent.click(screen.getByRole("button", { name: /^Projects/ }));
    expect(behind).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("button", { name: /^Projects/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(names()).toHaveLength(4);
    await userEvent.click(screen.getByRole("button", { name: /Over budget/ }));
    expect(names()).toEqual(["Villas Phase 2"]);
  });

  it("the Needs attention filter keeps red or amber indexes and anything waiting", async () => {
    renderPage(ROWS);
    await screen.findByRole("table");
    await userEvent.click(screen.getByRole("tab", { name: "Needs attention" }));
    expect(names()).toEqual(["Tower A", "Mall extension", "Villas Phase 2"]);
    await userEvent.click(screen.getByRole("tab", { name: "All" }));
    expect(names()).toHaveLength(4);
  });
});

describe("Waiting on you", () => {
  it("is ordered by next due, with overdue and due-in sentences and day badges", async () => {
    renderPage(ROWS);
    const lines = await screen.findAllByTestId("waiting-line");
    expect(
      lines.map(
        (l) => within(l).getByText(/^(Tower A|Mall extension|Villas Phase 2)$/).textContent,
      ),
    ).toEqual(["Villas Phase 2", "Tower A", "Mall extension"]);
    expect(lines[0]).toHaveTextContent(`2 letters to answer ${DOT} Overdue by 2 days`);
    expect(lines[1]).toHaveTextContent(`1 deadline ${DOT} Due in 3 days`);
    expect(lines[2]).toHaveTextContent(`1 change record to review ${DOT} Due in 9 days`);
    const badges = screen.getAllByTestId("waiting-badge");
    expect(badges.map((b) => b.textContent)).toEqual(["2d", "3d", "9d"]);
    expect(badges[0].className).toContain("bg-tint-red");
    expect(badges[1].className).toContain("bg-tint-red");
    expect(badges[2].className).toContain("bg-tint-amber");
  });

  it("links to deadlines, else correspondence, else change records", async () => {
    renderPage(ROWS);
    const lines = await screen.findAllByTestId("waiting-line");
    expect(lines.map((l) => l.getAttribute("href"))).toEqual([
      "/projects/pC/correspondence",
      "/projects/pA/deadlines",
      "/projects/pB/change-records",
    ]);
  });

  it("shows a dash badge without a date, and Due today", async () => {
    renderPage([
      row({ project_id: "x", name: "No date", waiting: waiting({ mail: 1 }) }),
      row({
        project_id: "y",
        name: "Today",
        waiting: waiting({ deadlines: 2, next_due: "2026-11-27" }),
      }),
    ]);
    const lines = await screen.findAllByTestId("waiting-line");
    expect(lines[0]).toHaveTextContent(`2 deadlines ${DOT} Due today`);
    expect(lines[1]).toHaveTextContent("1 letter to answer");
    expect(screen.getAllByTestId("waiting-badge").map((b) => b.textContent)).toEqual(["0d", "–"]);
  });

  it("shows at most six lines, then Show all sets the Needs attention filter", async () => {
    const many = Array.from({ length: 8 }, (_, i) =>
      row({
        project_id: `m${i}`,
        name: `Many ${i}`,
        waiting: waiting({ deadlines: 1, next_due: `2026-12-${String(10 + i).padStart(2, "0")}` }),
      }),
    );
    renderPage([...many, row({ project_id: "q", name: "Quiet" })]);
    expect(await screen.findAllByTestId("waiting-line")).toHaveLength(6);
    await userEvent.click(screen.getByRole("button", { name: "Show all" }));
    expect(screen.getByRole("tab", { name: "Needs attention" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(names()).toHaveLength(8);
  });

  it("says nothing is waiting, and nothing needs attention, when so", async () => {
    renderPage([row({ project_id: "q", name: "Quiet" })]);
    expect(await screen.findByText("Nothing is waiting on you.")).toBeInTheDocument();
    expect(screen.getByText("No project needs attention.")).toBeInTheDocument();
  });
});

describe("Needs attention", () => {
  it("lists behind-schedule rows in red and over-budget rows in amber, worst first", async () => {
    renderPage(ROWS);
    const behind = await screen.findAllByTestId("attention-behind");
    expect(behind).toHaveLength(2);
    expect(behind[0]).toHaveTextContent(`Tower A ${DOT} 45 days behind schedule`);
    expect(behind[0]).toHaveTextContent(`SPI 0.91 ${DOT} 2 notices from the other side`);
    expect(behind[0].className).toContain("bg-tint-red");
    expect(behind[0]).toHaveAttribute("href", "/projects/pA/schedule");
    expect(behind[1]).toHaveTextContent(`Mall extension ${DOT} 30 days behind schedule`);
    const over = screen.getByTestId("attention-over");
    expect(over).toHaveTextContent(`Villas Phase 2 ${DOT} over budget`);
    expect(over).toHaveTextContent("CPI 0.94");
    expect(over.className).toContain("bg-tint-amber");
    expect(over).toHaveAttribute("href", "/projects/pC/cost");
  });
});

describe("Portfolio states", () => {
  it("shows skeleton blocks while loading, then makes exactly one request", async () => {
    const { get, list } = renderPage(ROWS);
    expect(screen.getByTestId("portfolio-loading")).toBeInTheDocument();
    await screen.findByRole("table");
    expect(screen.queryByTestId("portfolio-loading")).toBeNull();
    expect(get).toHaveBeenCalledTimes(1);
    expect(list).not.toHaveBeenCalled();
  });

  it("on a second visit shows the stored rows at once, then the refreshed ones", async () => {
    const first = renderPage(ROWS);
    await screen.findByRole("table");
    first.unmount();

    const refreshed = [{ ...ROWS[0], name: "Tower A renamed" }, ...ROWS.slice(1)];
    let finish!: (rows: PortfolioRow[]) => void;
    vi.spyOn(overviewApi, "getPortfolioTable").mockImplementation(
      () => new Promise((resolve) => (finish = resolve)),
    );
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        {withEntitlements(<PortfolioPage />)}
      </NextIntlClientProvider>,
    );
    // no skeleton: the table of the first visit is there before anything has been awaited
    expect(screen.queryByTestId("portfolio-loading")).toBeNull();
    expect(names()).toContain("Tower A");
    await act(async () => finish(refreshed));
    expect(names()).toContain("Tower A renamed");
  });

  it("shows the empty state with a link to Projects, and no cards or table", async () => {
    renderPage([]);
    expect(await screen.findByText("No projects yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to projects" })).toHaveAttribute(
      "href",
      "/projects",
    );
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryByRole("group", { name: en.portfolio.kpi.label })).toBeNull();
  });

  it("shows a notice when the request fails, not a blank page", async () => {
    renderPage(new ApiError(500, "boom", "server_error"));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(screen.queryByTestId("portfolio-loading")).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("renders in Arabic with right-to-left plural forms and Latin digits", async () => {
    renderPage(ROWS, "ar");
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("صباح الخير");
    expect(
      await screen.findByRole("tab", { name: ar.portfolio.table.attention }),
    ).toBeInTheDocument();
    const lines = screen.getAllByTestId("waiting-line");
    expect(lines[0]).toHaveTextContent("متأخر بمقدار 2 يومان");
    expect(lines[1]).toHaveTextContent("يستحق خلال 3 أيام");
  });
});

describe("Home", () => {
  const project = (contract_role: PmoProjectView["contract_role"]): PmoProjectView => ({
    id: "p1",
    name: "P1",
    code: "P1",
    contract_role,
    created_at: "2026-11-01T00:00:00Z",
  });

  function renderGate(gate: React.ReactNode, projects: Promise<PmoProjectView[]>) {
    vi.spyOn(pmoApi, "listProjects").mockReturnValue(projects);
    return render(
      <NextIntlClientProvider locale="en" messages={en}>
        {withEntitlements(<ProjectsProvider>{gate}</ProjectsProvider>, entitlements())}
      </NextIntlClientProvider>,
    );
  }

  it.each([
    ["employer", "/portfolio"],
    ["contractor", "/notices"],
  ] as const)("opens on the work: a company on the %s side goes to %s", async (role, path) => {
    nav.replace.mockClear();
    renderGate(<HomeGate />, Promise.resolve([project(role)]));
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith(path));
    expect(screen.queryByTestId("launchpad")).toBeNull();
  });

  it("waits for the project list before choosing", async () => {
    nav.replace.mockClear();
    renderGate(<HomeGate />, new Promise(() => {}));
    await act(async () => {});
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("keeps the launchpad under All modules, with Portfolio one click away", async () => {
    renderGate(<ModulesGate />, Promise.resolve([project("employer")]));
    expect(await screen.findByTestId("launchpad")).toBeInTheDocument();
    // The heading matches the menu item and the breadcrumb, not "Home"
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(en.nav.modules);
    expect(
      screen.getByRole("link", { name: en.home.functions.portfolio.dashboard }),
    ).toHaveAttribute("href", "/portfolio");
  });

  it("shows the Portfolio's figures and schedule health above the modules, each opening the Portfolio", async () => {
    clearCache();
    vi.spyOn(overviewApi, "getPortfolioTable").mockResolvedValue(ROWS);
    renderGate(<ModulesGate />, Promise.resolve([project("employer")]));
    const stats = within(await screen.findByTestId("home-stats"));
    expect(stats.getByRole("heading", { level: 2 })).toHaveTextContent(en.home.stats.title);
    const card = (name: string) => stats.getByRole("link", { name: new RegExp(name) });
    // The same figures as the Portfolio's own cards: 4 projects, 2 behind, 1 over, 4 waiting.
    expect(card(en.portfolio.kpi.projects)).toHaveTextContent("4");
    expect(card(en.portfolio.kpi.behind)).toHaveTextContent("2");
    expect(card(en.portfolio.kpi.behind)).toHaveAttribute("href", "/portfolio?attention=behind");
    expect(card(en.portfolio.kpi.over)).toHaveTextContent("1");
    expect(card(en.portfolio.kpi.over)).toHaveAttribute("href", "/portfolio?attention=over");
    expect(card(en.portfolio.kpi.waiting)).toHaveTextContent("4");
    expect(stats.getByRole("link", { name: en.home.stats.open })).toHaveAttribute(
      "href",
      "/portfolio",
    );
    expect(stats.getByTestId("home-schedule-health")).toHaveTextContent(
      en.charts.titles.scheduleHealth,
    );
    // It comes before the modules.
    const stripFirst =
      screen.getByTestId("home-stats").compareDocumentPosition(screen.getByTestId("module-cost")) &
      Node.DOCUMENT_POSITION_FOLLOWING;
    expect(stripFirst).toBeTruthy();
  });

  it("shows no figures to a contractor-only company, nor when the table fails or is empty", async () => {
    clearCache();
    const get = vi.spyOn(overviewApi, "getPortfolioTable").mockResolvedValue(ROWS);
    const first = renderGate(<ModulesGate />, Promise.resolve([project("contractor")]));
    await screen.findByTestId("launchpad");
    expect(screen.queryByTestId("home-stats")).toBeNull();
    expect(get).not.toHaveBeenCalled();
    first.unmount();

    for (const answer of [Promise.reject(new ApiError(500, "boom")), Promise.resolve([])]) {
      clearCache();
      answer.catch(() => {});
      get.mockReturnValue(answer as Promise<PortfolioRow[]>);
      const view = renderGate(<ModulesGate />, Promise.resolve([project("employer")]));
      await screen.findByTestId("launchpad");
      await waitFor(() => expect(screen.queryByTestId("home-stats-loading")).toBeNull());
      expect(screen.queryByTestId("home-stats")).toBeNull();
      view.unmount();
    }
  });

  it("puts a photo on every module tile, in grey when the module is not licensed", async () => {
    renderGate(<ModulesGate />, Promise.resolve([project("contractor")]));
    await screen.findByTestId("launchpad");
    const tiles = within(screen.getByRole("list", { name: en.home.modulesLabel })).getAllByRole(
      "button",
    );
    expect(tiles.length).toBeGreaterThan(5);
    for (const tile of tiles) {
      const key = tile.dataset.testid!.slice("module-".length);
      const photo = within(tile).getByTestId(`tile-photo-${key}`);
      expect(photo.getAttribute("src")).toMatch(new RegExp(`modules(%2F|/)${key}\\.webp`));
      // Decorative: the tile's name says what it is.
      expect(photo).toHaveAttribute("alt", "");
      expect(photo.className.includes("grayscale")).toBe(
        within(tile).queryByText(en.home.locked) !== null,
      );
    }
  });
});

describe("Portfolio filters in the address", () => {
  // Tower A has one deadline in the next 7 days, Villas Phase 2 has two
  const WEEK_ROWS = ROWS.map((r) =>
    r.project_id === "pA"
      ? { ...r, waiting: { ...r.waiting, deadlines_week: 1 } }
      : r.project_id === "pC"
        ? { ...r, waiting: { ...r.waiting, deadlines_week: 2 } }
        : r,
  );

  it("keeps the filter in the URL", async () => {
    renderPage(WEEK_ROWS);
    await screen.findByRole("table");
    const card = screen.getByRole("button", { name: /Deadlines this week/ });
    expect(card).toHaveTextContent("3");
    await userEvent.click(card);
    expect(window.location.search).toBe("?attention=week");
    expect(card).toHaveAttribute("aria-pressed", "true");
    expect(names()).toEqual(["Tower A", "Villas Phase 2"]);
    await userEvent.click(card);
    expect(window.location.search).toBe("");
    expect(names()).toHaveLength(4);
  });

  it("opens a filtered link with the same rows and the card pressed", async () => {
    renderPage(WEEK_ROWS, "en", "?attention=week");
    await screen.findByRole("table");
    expect(names()).toEqual(["Tower A", "Villas Phase 2"]);
    expect(screen.getByRole("button", { name: /Deadlines this week/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(screen.getByRole("tab", { name: "Due this week" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  it("filters by role from the address, and Clear filters empties it", async () => {
    renderPage(ROWS, "en", "?role=contractor");
    await screen.findByRole("table");
    expect(names()).toEqual(["Villas Phase 2"]);
    expect(screen.getByRole("button", { name: /^Projects/ })).toHaveTextContent("1");
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(names()).toHaveLength(4);
    expect(window.location.search).toBe("");
  });

  it.each([
    ["behind", /Behind schedule/, ["Tower A", "Mall extension"]],
    ["over", /Over budget/, ["Villas Phase 2"]],
  ])("opens ?attention=%s with that card pressed and its rows", async (value, label, expected) => {
    renderPage(WEEK_ROWS, "en", `?attention=${value}`);
    await screen.findByRole("table");
    expect(names()).toEqual(expected);
    expect(screen.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true");
  });

  it("puts the Behind schedule card in the URL, and a reload keeps it", async () => {
    renderPage(WEEK_ROWS);
    await screen.findByRole("table");
    await userEvent.click(screen.getByRole("button", { name: /Behind schedule/ }));
    expect(window.location.search).toBe("?attention=behind");
  });

  it("filters Developer as employer plus employer_agent", async () => {
    renderPage(ROWS, "en", "?role=developer");
    await screen.findByRole("table");
    expect(names()).toEqual(["Tower A", "Mall extension", "School block C"]);
    expect(screen.getByRole("button", { name: /^Projects/ })).toHaveTextContent("3");
  });

  it("ignores an unknown value as if absent", async () => {
    renderPage(ROWS, "en", "?role=nobody&attention=sideways");
    await screen.findByRole("table");
    expect(names()).toHaveLength(4);
  });

  it("makes one Overview request and nothing else", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const { get } = renderPage(WEEK_ROWS);
    await screen.findByRole("table");
    await userEvent.click(screen.getByRole("button", { name: /Deadlines this week/ }));
    expect(get).toHaveBeenCalledTimes(1);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("keeps the Behind and Over cards when the scope matches no project", async () => {
    renderPage(ROWS, "en", "?q=zzzz");
    await screen.findByRole("group", { name: en.portfolio.kpi.label });
    expect(screen.getByRole("button", { name: /Behind schedule/ })).toHaveTextContent("0");
    expect(screen.getByRole("button", { name: /Over budget/ })).toHaveTextContent("0");
  });

  it("narrows the waiting and attention lists with the role filter", async () => {
    renderPage(ROWS, "en", "?role=contractor");
    await screen.findByRole("table");
    expect(screen.queryAllByTestId("attention-behind")).toHaveLength(0);
    expect(screen.getAllByTestId("waiting-line")).toHaveLength(1);
    expect(screen.getByTestId("waiting-line")).toHaveTextContent("Villas Phase 2");
  });
});
