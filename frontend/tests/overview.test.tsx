import { render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { describe, expect, it, vi } from "vitest";

import { ProjectDashboard } from "@/components/overview/ProjectDashboard";
import { buildNavItems, COMING_SOON_SLUGS } from "@/lib/nav";
import type { ProjectOverview, Unavailable } from "@/lib/overview-api";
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

function renderDashboard(view: ProjectOverview, locale: Locale = "en") {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(<ProjectDashboard view={view} />)}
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

describe("Project dashboard", () => {
  it("shows eight tiles in spec order with the screens' components", () => {
    renderDashboard(overview());
    expect(screen.getAllByTestId("overview-tile").map((t) => t.dataset.tile)).toEqual(TILE_ORDER);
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

  it("cost uses the developer's labels on a developer project", () => {
    renderDashboard(overview({ contract_role: "employer" }));
    const cost = within(tile("cost"));
    expect(cost.getByText(en.pmo.cost.developerColumns.committed)).toBeInTheDocument();
    expect(cost.getByText(en.pmo.cost.developerColumns.supplier_invoiced)).toBeInTheDocument();
  });

  it("tiles link to their screens", () => {
    renderDashboard(overview());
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
      deadlines: "/projects/p1/deadlines",
      watching: "/projects/p1/deadlines",
      correspondence: "/projects/p1/correspondence",
      changeRecords: "/projects/p1/change-records",
      dataHealth: "/projects/p1/imports",
    });
    expect(within(tile("dataHealth")).getByTestId("links-link")).toHaveAttribute(
      "href",
      "/projects/p1/imports?tab=links",
    );
  });

  it("leaves out the tile of a module that is not licensed, with no message", () => {
    renderDashboard(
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
    for (const key of [
      "finish",
      "earnedValue",
      "cost",
      "correspondence",
      "changeRecords",
      "dataHealth",
    ]) {
      expect(tile(key)).toBeUndefined();
    }
    expect(screen.queryByText("Not in your licence")).toBeNull();
    for (const key of ["deadlines", "watching"]) {
      expect(within(tile(key)).queryByText("Not in your licence")).toBeNull();
      expect(within(tile(key)).getByTestId("tile-link")).toBeInTheDocument();
    }
    expect(screen.getAllByTestId("overview-tile").map((t) => t.dataset.tile)).toEqual([
      "deadlines",
      "watching",
    ]);
  });

  it("gives a viewer earned value without money, CPI or BAC, and no cost tile", () => {
    renderDashboard(
      overview({
        cost: { unavailable: "not_permitted" },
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
    expect(tile("cost")).toBeUndefined();
    const ev = within(tile("earnedValue"));
    expect(ev.getByTestId("ev-spi")).toHaveTextContent("0.94");
    for (const id of ["ev-pv", "ev-ev", "ev-ac", "ev-cpi", "ev-bac"]) {
      expect(ev.queryByTestId(id)).toBeNull();
    }
    for (const label of [en.pmo.ev.pv, en.pmo.ev.ev, en.pmo.ev.ac, en.pmo.ev.cpi, en.pmo.ev.bac]) {
      expect(ev.queryByText(label)).toBeNull();
    }
    expect(screen.queryByText("Not in your licence")).toBeNull();
    expect(screen.getAllByTestId("overview-tile").map((t) => t.dataset.tile)).toEqual(
      TILE_ORDER.filter((key) => key !== "cost"),
    );
  });

  it("arabic keeps Latin digits in the counts and the window labels in Arabic", () => {
    renderDashboard(overview(), "ar");
    expect(within(tile("deadlines")).getByTestId("count-d14")).toHaveTextContent(
      `${ar.overview.tiles.deadlines.d14}6`,
    );
    expect(plain(within(tile("cost")).getByTestId("cost-budget").textContent)).toBe(
      money("2000000", "ar"),
    );
    expect(ar.overview.tiles.deadlines.d14).toBe("تستحق خلال 14 يومًا");
  });

  it("every new plural form keeps its number", () => {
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
  });
});

describe("Overview navigation", () => {
  const t = (key: string) => (en.nav as unknown as Record<string, string>)[key] ?? key;
  const portfolioItem = (isAdmin: boolean) =>
    buildNavItems(t, undefined, entitlements({ is_admin: isAdmin })).find(
      (i) => i.key === "portfolio",
    );

  it("is in the menu for every company user", () => {
    expect(portfolioItem(true)).toMatchObject({ href: "/portfolio", label: "Portfolio" });
    expect(portfolioItem(false)).toMatchObject({ href: "/portfolio" });
    expect(buildNavItems(t, undefined, null).find((i) => i.key === "portfolio")).toBeDefined();
  });

  it("is no longer a coming-soon slug (its own page serves it)", () => {
    expect(COMING_SOON_SLUGS).not.toContain("overview");
  });
});
