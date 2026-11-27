import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import OverviewPage from "@/app/[locale]/(portal)/portfolio/page";
import { formatDual } from "@/lib/hijri";
import { buildNavItems, COMING_SOON_SLUGS } from "@/lib/nav";
import {
  overviewApi,
  type PortfolioCard,
  type ProjectOverview,
  type Unavailable,
} from "@/lib/overview-api";
import type { EarnedValue } from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/portfolio",
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";
const ADMIN = entitlements({ is_admin: true });

function wrap(ui: React.ReactElement, locale: Locale = "en", ent = ADMIN) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(ui, ent)}
    </NextIntlClientProvider>,
  );
}

const NL: Unavailable = { unavailable: "not_licensed" };
const plain = (text: string | null) => (text ?? "").replace(/[  ]/g, " ");
const money = (amount: string, locale: Locale = "en", currency = "SAR") =>
  plain(
    new Intl.NumberFormat(`${locale}-u-nu-latn`, { style: "currency", currency }).format(
      Number(amount),
    ),
  );

const card = (over: Partial<PortfolioCard> = {}): PortfolioCard => ({
  project_id: "p1",
  name: "Tower A",
  contract_role: "contractor",
  forecast_finish: "2027-09-30T17:00:00",
  finish_moved_days: 5,
  spi: "0.94",
  cpi: "1.02",
  ours_due_14d: 3,
  theirs_late: 1,
  links_to_review: 7,
  ...over,
});

const EV: EarnedValue = {
  shown: true,
  reason: null,
  data_date: "2027-03-01T08:00:00",
  pv: "500000.0000",
  ev: "470000.0000",
  ac: "460000.0000",
  spi: "0.94",
  cpi: "1.02",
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
  contract_role: "contractor",
  as_of: "2027-03-10",
  finish_trend: [
    { data_date: "2027-01-01T08:00:00", finish: "2027-09-25T17:00:00" },
    { data_date: "2027-02-01T08:00:00", finish: "2027-09-30T17:00:00" },
  ],
  baseline_finish: "2027-09-20T17:00:00",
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
    as_of: { budget: "2027-02-28", commitment: null },
  },
  deadlines: { overdue: 2, d7: 4, d14: 6, d30: 9 },
  watching: { running: 3, received: 11, late: 2 },
  correspondence: { awaiting_reply: 8, overdue: 3 },
  change_records: {
    by_status: [
      { status: "Pending Review", count: 12 },
      { status: "Approved", count: 5 },
      { status: null, count: 1 },
    ],
    approved: 5,
    value: [{ currency: "SAR", amount: "250000.0000" }],
  },
  data_health: [
    { source: "p6_xer", last_import_at: "2027-03-02T09:00:00Z", skipped: 0 },
    { source: "erp", last_import_at: "2027-03-03T09:00:00Z", skipped: 4 },
    { source: "aconex", last_import_at: "2027-03-04T09:00:00Z", skipped: null },
  ],
  links: { proposed: 7, confirmed: 20 },
  ...over,
});

function mockApi(cards: PortfolioCard[] = [card()], view: ProjectOverview = overview()) {
  const portfolio = vi.spyOn(overviewApi, "getPortfolio").mockResolvedValue(cards);
  const project = vi.spyOn(overviewApi, "getProjectOverview").mockResolvedValue(view);
  return { portfolio, project };
}

const TILE_ORDER = [
  "finish",
  "earnedValue",
  "cost",
  "deadlines",
  "watching",
  "correspondence",
  "changeRecords",
  "dataHealth",
];

const tile = (key: string) =>
  screen.getAllByTestId("overview-tile").find((t) => t.dataset.tile === key)!;

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Overview screen", () => {
  it("admin sees portfolio and eight tiles", async () => {
    const { project } = mockApi([
      card(),
      card({ project_id: "p2", name: "Villa B", contract_role: "employer" }),
    ]);
    wrap(<OverviewPage />);

    const cards = await screen.findAllByTestId("portfolio-card");
    expect(cards).toHaveLength(2);
    const first = within(cards[0]);
    expect(first.getByText("Tower A")).toBeInTheDocument();
    expect(first.getByText(en.pmo.roles.contractor)).toBeInTheDocument();
    expect(first.getByTestId("card-finish")).toHaveTextContent(formatDual("2027-09-30", "en"));
    expect(first.getByTestId("card-finish")).toHaveTextContent("5 days later");
    expect(first.getByTestId("card-spi")).toHaveTextContent("0.94");
    expect(first.getByTestId("card-cpi")).toHaveTextContent("1.02");
    expect(first.getByTestId("card-due14")).toHaveTextContent("3");
    expect(first.getByTestId("card-late")).toHaveTextContent("1");
    expect(first.getByTestId("card-links")).toHaveTextContent("7");
    expect(within(cards[1]).getByText(en.pmo.roles.employer)).toBeInTheDocument();

    // the first project is selected and its dashboard shows, its tiles in spec order
    await waitFor(() => expect(screen.getAllByTestId("overview-tile")).toHaveLength(8));
    expect(project).toHaveBeenCalledWith("p1");
    expect(cards[0]).toHaveAttribute("aria-pressed", "true");
    expect(screen.getAllByTestId("overview-tile").map((t) => t.dataset.tile)).toEqual(TILE_ORDER);

    // as of the company's day
    expect(screen.getByTestId("overview-as-of")).toHaveTextContent(
      `As of ${formatDual("2027-03-10", "en")}`,
    );
    // reused screens' components
    expect(within(tile("finish")).getByTestId("finish-trend")).toBeInTheDocument();
    expect(within(tile("finish")).getAllByTestId("trend-point")).toHaveLength(2);
    expect(within(tile("earnedValue")).getByTestId("ev-spi")).toHaveTextContent("0.94");
    // cost with the contractor's labels
    const cost = within(tile("cost"));
    expect(cost.getByText(en.pmo.cost.columns.committed)).toBeInTheDocument();
    expect(plain(cost.getByTestId("cost-budget").textContent)).toBe(money("2000000"));
    expect(plain(cost.getByTestId("cost-supplier_invoiced").textContent)).toBe(money("300000"));
    // deadline windows are cumulative and say so
    const deadlines = within(tile("deadlines"));
    expect(deadlines.getByTestId("count-overdue")).toHaveTextContent("Overdue2");
    expect(deadlines.getByTestId("count-d7")).toHaveTextContent("Due within 7 days4");
    expect(deadlines.getByTestId("count-d14")).toHaveTextContent("Due within 14 days6");
    expect(deadlines.getByTestId("count-d30")).toHaveTextContent("Due within 30 days9");
    expect(deadlines.getByText(en.overview.tiles.deadlines.cumulative)).toBeInTheDocument();
    // watching: every notice received
    const watching = within(tile("watching"));
    expect(watching.getByTestId("count-received")).toHaveTextContent("11");
    expect(watching.getByTestId("count-late")).toHaveTextContent("2");
    expect(watching.getByText(en.overview.tiles.watching.allReceived)).toBeInTheDocument();
    // change records: each status as exported, the approved count and value; no "open"
    const changes = within(tile("changeRecords"));
    const statuses = changes.getAllByTestId("status-row");
    expect(statuses.map((r) => r.textContent)).toEqual([
      "Pending Review12",
      "Approved5",
      `${en.overview.tiles.changeRecords.noStatus}1`,
    ]);
    expect(changes.getByTestId("count-approved")).toHaveTextContent("5");
    expect(plain(changes.getByTestId("approved-value").textContent)).toBe(money("250000"));
    expect(changes.queryByText(/open/i)).toBeNull();
    // data health per source, and the links
    const health = within(tile("dataHealth"));
    expect(health.getAllByTestId("source-row").map((r) => r.dataset.source)).toEqual([
      "p6_xer",
      "erp",
      "aconex",
    ]);
    // an unknown skipped count is not a 0
    const skipped = health.getAllByTestId("source-row").map((r) => r.lastElementChild?.textContent);
    expect(skipped).toEqual(["0", "4", "—"]);
    expect(health.getByText(en.pmo.sources.erp)).toBeInTheDocument();
    expect(health.getByTestId("count-proposed")).toHaveTextContent("7");
    expect(health.getByTestId("count-confirmed")).toHaveTextContent("20");
  });

  it("opens on the first project with a forecast finish, not the first card", async () => {
    // The demo's developer view comes first and has no schedule yet.
    const { project } = mockApi([
      card({ project_id: "dev", name: "Resort (Developer view)", forecast_finish: null }),
      card({ project_id: "p2", name: "Package C2" }),
    ]);
    wrap(<OverviewPage />);
    const cards = await screen.findAllByTestId("portfolio-card");
    await waitFor(() => expect(project).toHaveBeenCalledWith("p2"));
    expect(project).not.toHaveBeenCalledWith("dev");
    expect(cards[1]).toHaveAttribute("aria-pressed", "true");
  });

  it("opens on the first card when no project has a forecast finish", async () => {
    const { project } = mockApi([
      card({ project_id: "a", forecast_finish: null }),
      card({ project_id: "b", forecast_finish: NL }),
    ]);
    wrap(<OverviewPage />);
    await waitFor(() => expect(project).toHaveBeenCalledWith("a"));
  });

  it("selecting another card shows that project's dashboard", async () => {
    const { project } = mockApi([card(), card({ project_id: "p2", name: "Villa B" })]);
    wrap(<OverviewPage />);
    const cards = await screen.findAllByTestId("portfolio-card");
    await userEvent.click(cards[1]);
    await waitFor(() => expect(project).toHaveBeenLastCalledWith("p2"));
    expect(cards[1]).toHaveAttribute("aria-pressed", "true");
  });

  it("cost uses the developer's labels on a developer project", async () => {
    mockApi([card({ contract_role: "employer" })], overview({ contract_role: "employer" }));
    wrap(<OverviewPage />);
    await waitFor(() => expect(screen.getAllByTestId("overview-tile")).toHaveLength(8));
    const cost = within(tile("cost"));
    expect(cost.getByText(en.pmo.cost.developerColumns.committed)).toBeInTheDocument();
    expect(cost.getByText(en.pmo.cost.developerColumns.supplier_invoiced)).toBeInTheDocument();
  });

  it("tiles link to their screens", async () => {
    mockApi();
    wrap(<OverviewPage />);
    await waitFor(() => expect(screen.getAllByTestId("overview-tile")).toHaveLength(8));
    const hrefs = Object.fromEntries(
      TILE_ORDER.map((key) => [
        key,
        within(tile(key)).getByTestId("tile-link").getAttribute("href"),
      ]),
    );
    expect(hrefs).toEqual({
      finish: "/projects/p1/schedule",
      earnedValue: "/projects/p1/cost",
      cost: "/projects/p1/cost",
      deadlines: "/notices?project=p1",
      watching: "/notices?project=p1",
      correspondence: "/projects/p1/correspondence",
      changeRecords: "/projects/p1/change-records",
      dataHealth: "/projects/p1/imports",
    });
    expect(within(tile("dataHealth")).getByTestId("links-link")).toHaveAttribute(
      "href",
      "/projects/p1/imports?tab=links",
    );
  });

  it("non-admin sees placeholder", () => {
    const { portfolio, project } = mockApi();
    wrap(<OverviewPage />, "en", entitlements({ is_admin: false }));
    expect(screen.getByText(en.comingSoon.title)).toBeInTheDocument();
    expect(screen.queryByTestId("portfolio-card")).toBeNull();
    expect(portfolio).not.toHaveBeenCalled();
    expect(project).not.toHaveBeenCalled();
  });

  it("not licensed tile", async () => {
    mockApi(
      [
        card({
          forecast_finish: NL,
          finish_moved_days: NL,
          spi: NL,
          cpi: NL,
          links_to_review: NL,
        }),
      ],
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
    );
    wrap(<OverviewPage />);
    await waitFor(() => expect(screen.getAllByTestId("overview-tile")).toHaveLength(8));
    for (const key of [
      "finish",
      "earnedValue",
      "cost",
      "correspondence",
      "changeRecords",
      "dataHealth",
    ]) {
      expect(within(tile(key)).getByText("Not in your licence")).toBeInTheDocument();
      expect(within(tile(key)).queryByTestId("tile-link")).toBeNull();
    }
    for (const key of ["deadlines", "watching"]) {
      expect(within(tile(key)).queryByText("Not in your licence")).toBeNull();
      expect(within(tile(key)).getByTestId("tile-link")).toBeInTheDocument();
    }
    const first = within(screen.getByTestId("portfolio-card"));
    expect(first.getByTestId("card-pmo-unavailable")).toHaveTextContent("Not in your licence");
    expect(first.getByTestId("card-due14")).toHaveTextContent("3");
  });

  it("arabic rtl and numbers keep sign", async () => {
    mockApi([card({ finish_moved_days: -3 })]);
    wrap(<OverviewPage />, "ar");
    const root = await screen.findByTestId("overview");
    expect(root).toHaveAttribute("dir", "rtl");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(ar.overview.title);
    const first = within(screen.getByTestId("portfolio-card"));
    expect(first.getByTestId("card-finish")).toHaveTextContent("تبكير 3 أيام");
    expect(first.getByTestId("card-finish")).toHaveTextContent(formatDual("2027-09-30", "ar"));
    await waitFor(() => expect(screen.getAllByTestId("overview-tile")).toHaveLength(8));
    // Latin digits in the counts, and the window labels in Arabic
    expect(within(tile("deadlines")).getByTestId("count-d14")).toHaveTextContent(
      `${ar.overview.tiles.deadlines.d14}6`,
    );
    expect(plain(within(tile("cost")).getByTestId("cost-budget").textContent)).toBe(
      money("2000000", "ar"),
    );
    expect(screen.getByTestId("overview-as-of")).toHaveTextContent(
      `حتى ${formatDual("2027-03-10", "ar")}`,
    );
    expect(ar.overview.tiles.deadlines.d14).toBe("تستحق خلال 14 يومًا");
  });

  it("every new plural form keeps its number, and new text names Manara", () => {
    const walk = (node: unknown, out: string[] = []): string[] => {
      if (typeof node === "string") out.push(node);
      else if (node && typeof node === "object") Object.values(node).forEach((v) => walk(v, out));
      return out;
    };
    for (const messages of [en, ar]) {
      for (const text of walk(messages.overview)) {
        if (!text.includes(", plural,")) continue;
        const forms = [...text.matchAll(/(?:zero|one|two|few|many|other) \{([^{}]*)\}/g)];
        expect(forms.length, text).toBeGreaterThan(0);
        for (const [, form] of forms) expect(form, text).toContain("#");
      }
      const all = walk(messages.overview).join(" ");
      expect(all).not.toMatch(/time-barred|invalid|سقط|باطل|Bina|بناء/i);
    }
    expect(en.overview.intro).toContain("Manara");
    expect(ar.overview.intro).toContain("منارة");
  });
});

describe("Overview navigation", () => {
  const t = (key: string) => (en.nav as Record<string, string>)[key] ?? key;
  const overviewItem = (isAdmin: boolean) =>
    buildNavItems(t, undefined, entitlements({ is_admin: isAdmin })).find(
      (i) => i.key === "overview",
    );

  it("is open for admins and Soon for everyone else", () => {
    expect(overviewItem(true)).toMatchObject({ href: "/portfolio", enabled: true });
    expect(overviewItem(false)).toMatchObject({ href: "/portfolio", enabled: false });
    expect(buildNavItems(t, undefined, null).find((i) => i.key === "overview")?.enabled).toBe(
      false,
    );
  });

  it("is no longer a coming-soon slug (its own page serves it)", () => {
    expect(COMING_SOON_SLUGS).not.toContain("overview");
  });
});
