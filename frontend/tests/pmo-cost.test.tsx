import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import PmoCostPage from "@/app/[locale]/(portal)/projects/[id]/cost/page";
import { EarnedValuePanel } from "@/components/pmo/EarnedValuePanel";
import { LeftOutNotice } from "@/components/pmo/LeftOutNotice";
import { EntitlementsProvider } from "@/components/licence/EntitlementsProvider";
import * as entitlementsApi from "@/lib/entitlements";
import type { Entitlements } from "@/lib/entitlements";
import { formatDual } from "@/lib/hijri";
import {
  PAGE_SIZE,
  pmoApi,
  type ContractRole,
  type CostElementsView,
  type CostLineView,
  type EarnedValue,
  type PmoProjectView,
} from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { VIEWER, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/cost",
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";

function wrap(ui: React.ReactElement, locale: Locale = "en", ent?: Entitlements | null) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {ent === undefined ? withEntitlements(ui) : withEntitlements(ui, ent as Entitlements)}
    </NextIntlClientProvider>,
  );
}

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

/** Text with no-break spaces as plain spaces (toHaveTextContent folds them in what it reads). */
const plain = (text: string | null) => (text ?? "").replace(/[  ]/g, " ");

/** An amount as the screen shows it: the locale's currency format with Latin digits. */
const money = (amount: string, locale: Locale = "en", currency = "SAR") =>
  plain(
    new Intl.NumberFormat(`${locale}-u-nu-latn`, { style: "currency", currency }).format(
      Number(amount),
    ),
  );

const project = (role: ContractRole = "contractor"): PmoProjectView => ({
  id: "p1",
  name: "Tower A",
  code: "TA",
  contract_role: role,
  created_at: "2027-01-01T08:00:00Z",
});

const COST: CostElementsView = {
  currency: "SAR",
  items: [
    {
      cost_element_id: "e1",
      code: "C-100",
      name: "Concrete works",
      budget: "1000000.0000",
      committed: "750000.5000",
      actual: "420000.2500",
      supplier_invoiced: "300000.0000",
      billed: "500000.0000",
      received: "450000.0000",
    },
    {
      cost_element_id: "e2",
      code: "C-200",
      name: null,
      budget: "250000.0000",
      committed: "0",
      actual: "12.3400",
      supplier_invoiced: "0",
      billed: "0",
      received: "0",
    },
  ],
  total: 2,
  // The backend sums the totals; the screen shows them as sent and never adds amounts itself
  // (these differ from the items' sum on purpose).
  totals: {
    budget: "1250000.0100",
    committed: "750000.5000",
    actual: "420012.5900",
    supplier_invoiced: "300000.0000",
    billed: "500000.0000",
    received: "450000.0000",
  },
  left_out: {},
  as_of: { budget: "2027-03-31", commitment: null },
};

const EV: EarnedValue = {
  shown: true,
  reason: null,
  data_date: "2027-04-05T00:00:00",
  pv: "900000.0000",
  ev: "850000.0000",
  ac: "800000.0000",
  spi: "0.94",
  cpi: "1.06",
  cpi_reason: null,
  elements_counted: 2,
  elements_left_out: 0,
  not_in_baseline: 0,
  bac: "1250000.0000",
  bac_source: "erp_budget",
  activities_left_out: 0,
  lines_left_out: {},
};

const line = (over: Partial<CostLineView> = {}): CostLineView => ({
  id: "l1",
  kind: "actual_cost",
  erp_line_id: "100-1",
  posting_date: "2027-02-14",
  document_ref: "DOC-77",
  description: "Ready-mix concrete",
  party: "Gulf Ready Mix",
  amount_project: "15000.0000",
  project_currency: "SAR",
  amount_txn: "4000.0000",
  txn_currency: "USD",
  flag: null,
  ...over,
});

function mockApi(
  role: ContractRole = "contractor",
  cost: CostElementsView = COST,
  ev: EarnedValue = EV,
) {
  vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project(role)]);
  vi.spyOn(pmoApi, "listCostElements").mockResolvedValue(cost);
  vi.spyOn(pmoApi, "getEarnedValue").mockResolvedValue(ev);
}

const page = (locale: Locale = "en") => wrap(<PmoCostPage params={params({ id: "p1" })} />, locale);

const headers = () =>
  within(screen.getByRole("table", { name: en.pmo.cost.tableCaption }))
    .getAllByRole("columnheader")
    .map((h) => h.textContent);

afterEach(() => {
  vi.restoreAllMocks();
});

describe("PMO cost: who sees it", () => {
  function spies() {
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project()]);
    return [
      vi.spyOn(pmoApi, "listCostElements").mockResolvedValue(COST),
      vi.spyOn(pmoApi, "getEarnedValue").mockResolvedValue(EV),
      vi.spyOn(pmoApi, "listElementLines").mockResolvedValue({ items: [], total: 0 }),
      vi.spyOn(pmoApi, "listElementSnapshotLines").mockResolvedValue({ as_of: null, items: [] }),
    ];
  }

  it.each(["en", "ar"] as const)(
    "a viewer gets the no-permission notice and no cost request (%s)",
    async (locale) => {
      const calls = spies();
      wrap(<PmoCostPage params={params({ id: "p1" })} />, locale, VIEWER);
      const messages = locale === "ar" ? ar : en;
      expect(await screen.findByRole("alert")).toHaveTextContent(
        messages.documents.errors.codes.forbidden,
      );
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
      expect(screen.queryByTestId("cost-row")).toBeNull();
      expect(screen.queryByTestId("earned-value")).toBeNull();
      for (const call of calls) expect(call).not.toHaveBeenCalled();
    },
  );

  it("while the entitlements load: no cost request and no notice yet", async () => {
    const calls = spies();
    wrap(<PmoCostPage params={params({ id: "p1" })} />, "en", null);
    expect(await screen.findByRole("status")).toHaveTextContent(en.pmo.cost.loading);
    expect(screen.queryByRole("alert")).toBeNull();
    for (const call of calls) expect(call).not.toHaveBeenCalled();
  });

  it("says why when the entitlements cannot be read, with no cost request", async () => {
    const calls = spies();
    vi.spyOn(entitlementsApi, "fetchEntitlements").mockRejectedValue(new Error("down"));
    render(
      <NextIntlClientProvider locale="en" messages={en}>
        <EntitlementsProvider>
          <PmoCostPage params={params({ id: "p1" })} />
        </EntitlementsProvider>
      </NextIntlClientProvider>,
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(en.documents.errors.generic);
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    for (const call of calls) expect(call).not.toHaveBeenCalled();
  });

  it("every other reader gets the cost as before", async () => {
    const [elements, ev] = spies();
    page();
    expect(await screen.findAllByTestId("cost-row")).toHaveLength(2);
    expect(await screen.findByTestId("earned-value")).toBeInTheDocument();
    expect(elements).toHaveBeenCalledTimes(1);
    expect(ev).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("PMO cost", () => {
  it("has one h1; the cost table and an element's lines table carry captions", async () => {
    mockApi("employer");
    vi.spyOn(pmoApi, "listElementLines").mockResolvedValue({ items: [line()], total: 1 });
    page();
    const rows = await screen.findAllByTestId("cost-row");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(
      screen.getByRole("heading", { level: 2, name: en.pmo.cost.tableCaption }),
    ).toBeInTheDocument();
    await userEvent.click(within(rows[0]).getByRole("button", { name: "Lines of C-100" }));
    const panel = await screen.findByTestId("element-lines");
    await within(panel).findAllByTestId("line-row");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    for (const table of screen.getAllByRole("table")) {
      expect(table.querySelector("caption")?.textContent).toBeTruthy();
    }
    expect(
      within(panel).getByRole("table", { name: en.pmo.cost.lines.tableCaption }),
    ).toBeInTheDocument();
  });

  it("cost totals row and money format", async () => {
    mockApi();
    page();
    const rows = await screen.findAllByTestId("cost-row");
    expect(rows).toHaveLength(2);
    const cells = within(rows[0]).getAllByRole("cell");
    expect(cells.map((c) => plain(c.textContent))).toEqual([
      "C-100",
      "Concrete works",
      money("1000000.0000"),
      money("750000.5000"),
      money("420000.2500"),
      money("300000.0000"),
      money("500000.0000"),
      money("450000.0000"),
      expect.any(String), // the drill-down button
    ]);
    expect(money("750000.5000")).toBe("SAR 750,000.50");
    const totals = screen.getByTestId("totals-row");
    expect(totals).toHaveTextContent(en.pmo.cost.total);
    expect(
      within(totals)
        .getAllByRole("cell")
        .map((c) => plain(c.textContent)),
    ).toEqual([
      en.pmo.cost.total,
      money("1250000.0100"),
      money("750000.5000"),
      money("420012.5900"),
      money("300000.0000"),
      money("500000.0000"),
      money("450000.0000"),
      "",
    ]);
    // the as-of dates, in both calendars
    expect(screen.getByTestId("as-of-budget")).toHaveTextContent(formatDual("2027-03-31", "en"));
    expect(screen.getByTestId("as-of-commitment")).toHaveTextContent(en.pmo.cost.notImported);
  });

  it("cost elements come a page at a time, with the totals over every element", async () => {
    const element = (i: number) => ({
      ...COST.items[0],
      cost_element_id: `e${i}`,
      code: `C-${String(i).padStart(5, "0")}`,
    });
    const pageOf = (offset: number): CostElementsView => ({
      ...COST,
      items: Array.from({ length: Math.min(PAGE_SIZE, 120 - offset) }, (_, i) =>
        element(offset + i),
      ),
      total: 120,
    });
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([project()]);
    const list = vi
      .spyOn(pmoApi, "listCostElements")
      .mockImplementation(async (_id, offset = 0) => pageOf(offset));
    const ev = vi.spyOn(pmoApi, "getEarnedValue").mockResolvedValue(EV);
    page();
    expect(await screen.findAllByTestId("cost-row")).toHaveLength(PAGE_SIZE);
    expect(list).toHaveBeenLastCalledWith("p1", 0, undefined, "");
    expect(screen.getByText("1–50 of 120")).toBeInTheDocument();
    const totals = () =>
      plain(within(screen.getByTestId("totals-row")).getAllByRole("cell")[1].textContent);
    expect(totals()).toBe(money("1250000.0100"));

    await userEvent.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(list).toHaveBeenLastCalledWith("p1", 50, undefined, ""));
    await userEvent.click(screen.getByRole("button", { name: en.pmo.pager.next }));
    await waitFor(() => expect(screen.getAllByTestId("cost-row")).toHaveLength(20));
    expect(screen.getByText("101–120 of 120")).toBeInTheDocument();
    expect(screen.getAllByTestId("cost-row")[0]).toHaveTextContent("C-00100");
    expect(totals()).toBe(money("1250000.0100")); // the same totals row on every page
    expect(ev).toHaveBeenCalledTimes(1); // paging does not ask for earned value again
  });

  it("Money builds one number format per locale and currency", async () => {
    const spy = vi.spyOn(Intl, "NumberFormat");
    mockApi();
    page();
    await screen.findAllByTestId("cost-row");
    // The summary's short amounts have their own (compact) format.
    const sar = spy.mock.calls.filter(
      ([, o]) => o?.currency === "SAR" && o?.notation !== "compact",
    );
    expect(sar.length).toBeLessThanOrEqual(1); // 2 rows and the totals: 18 amounts
  });

  it("cost totals in Arabic keep the exact digits", async () => {
    mockApi();
    page("ar");
    const totals = await screen.findByTestId("totals-row");
    expect(totals).toHaveTextContent(ar.pmo.cost.total);
    expect(totals).toHaveTextContent(money("1250000.0100", "ar"));
    expect(screen.getByTestId("as-of-budget")).toHaveTextContent(formatDual("2027-03-31", "ar"));
  });

  it("shows no table and says so when the project has no cost elements", async () => {
    mockApi("contractor", {
      ...COST,
      items: [],
      total: 0,
      totals: {
        budget: "0",
        committed: "0",
        actual: "0",
        supplier_invoiced: "0",
        billed: "0",
        received: "0",
      },
    });
    page();
    expect(await screen.findByText(en.pmo.cost.empty)).toBeInTheDocument();
    expect(screen.queryByTestId("totals-row")).toBeNull();
  });

  const contractor = [
    en.pmo.cost.columns.code,
    en.pmo.cost.columns.name,
    "Budget",
    "Committed",
    "Actual cost",
    "Supplier invoiced",
    "Billed",
    "Received",
    en.pmo.cost.columns.lines,
  ];
  const developer = [
    en.pmo.cost.columns.code,
    en.pmo.cost.columns.name,
    "Budget",
    "Committed (contracts awarded)",
    "Actual cost",
    "Contractor and consultant invoices",
    "Billed to buyers",
    "Received from buyers",
    en.pmo.cost.columns.lines,
  ];

  it.each<[ContractRole, string[]]>([
    ["contractor", contractor],
    ["employer", developer],
    ["employer_agent", developer],
  ])("cost labels follow contract role (%s)", async (role, expected) => {
    mockApi(role);
    page();
    await screen.findAllByTestId("cost-row");
    expect(headers()).toEqual(expected);
  });

  it("cost labels follow contract role in Arabic", async () => {
    mockApi("employer");
    page("ar");
    await screen.findAllByTestId("cost-row");
    const table = screen.getByRole("table", { name: ar.pmo.cost.tableCaption });
    const said = within(table)
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    expect(said).toContain(ar.pmo.cost.developerColumns.committed);
    expect(said).toContain(ar.pmo.cost.developerColumns.supplier_invoiced);
    expect(said).toContain(ar.pmo.cost.developerColumns.billed);
    expect(said).toContain(ar.pmo.cost.developerColumns.received);
    expect(said).not.toContain(ar.pmo.cost.columns.billed);
  });

  it("no cost text says 'the contractor' when it means the user", () => {
    for (const messages of [en.pmo.cost, en.pmo.ev]) {
      expect(JSON.stringify(messages)).not.toMatch(/the contractor/i);
    }
  });

  it("left out notice counts", () => {
    wrap(
      <LeftOutNotice
        leftOut={{
          "actual_cost.no_project_amount": 2,
          "budget.no_project_amount": 1,
          "receipt.currency_mismatch": 1,
        }}
      />,
    );
    expect(screen.getByTestId("left-out-no-amount")).toHaveTextContent(
      "3 lines have no project-currency amount and are left out of totals.",
    );
    expect(screen.getByTestId("left-out-currency")).toHaveTextContent(
      "1 line is in another currency and is left out of totals.",
    );
  });

  it("left out notice: each sentence only when its count is above 0", () => {
    const { rerender } = wrap(<LeftOutNotice leftOut={{ "actual_cost.currency_mismatch": 4 }} />);
    expect(screen.queryByTestId("left-out-no-amount")).toBeNull();
    expect(screen.getByTestId("left-out-currency")).toHaveTextContent(
      "4 lines are in another currency and are left out of totals.",
    );
    rerender(
      <NextIntlClientProvider locale="en" messages={en}>
        <LeftOutNotice leftOut={{}} />
      </NextIntlClientProvider>,
    );
    expect(screen.queryByTestId("left-out-currency")).toBeNull();
    expect(screen.queryByTestId("left-out-no-amount")).toBeNull();
  });

  it("left out notice in Arabic keeps the number in every form", () => {
    for (const n of [1, 2, 3, 11, 100]) {
      const { unmount } = wrap(
        <LeftOutNotice
          leftOut={{ "actual_cost.no_project_amount": n, "budget.currency_mismatch": n }}
        />,
        "ar",
      );
      expect(screen.getByTestId("left-out-no-amount").textContent).toBe(
        ar.pmo.cost.leftOut.noAmount.replace("{count}", String(n)),
      );
      expect(screen.getByTestId("left-out-currency").textContent).toBe(
        ar.pmo.cost.leftOut.currency.replace("{count}", String(n)),
      );
      unmount();
    }
  });

  it("the page shows the left-out notice from the API counts", async () => {
    mockApi("contractor", { ...COST, left_out: { "actual_cost.no_project_amount": 5 } });
    page();
    expect(await screen.findByTestId("left-out-no-amount")).toHaveTextContent(
      "5 lines have no project-currency amount and are left out of totals.",
    );
  });

  it("earned value with the data date", () => {
    wrap(<EarnedValuePanel ev={EV} currency="SAR" />);
    const panel = screen.getByTestId("earned-value");
    expect(within(panel).getByTestId("ev-pv")).toHaveTextContent(money("900000.0000"));
    expect(within(panel).getByTestId("ev-ev")).toHaveTextContent(money("850000.0000"));
    expect(within(panel).getByTestId("ev-ac")).toHaveTextContent(money("800000.0000"));
    expect(within(panel).getByTestId("ev-spi")).toHaveTextContent("0.94");
    expect(within(panel).getByTestId("ev-cpi")).toHaveTextContent("1.06");
    expect(within(panel).getByTestId("ev-bac")).toHaveTextContent(money("1250000.0000"));
    expect(within(panel).getByTestId("ev-bac")).toHaveTextContent(en.pmo.ev.bacSources.erp_budget);
    expect(panel).toHaveTextContent(formatDual("2027-04-05", "en"));
    expect(screen.queryByTestId("ev-left-out")).toBeNull();
  });

  it.each([
    ["no_schedule", "No P6 update imported yet."],
    ["no_links", "No P6 activities are linked to cost elements yet."],
    ["no_baseline", "Flag a baseline update to compute planned value."],
    ["no_budget", "Linked cost elements have no budget or cost-loaded figure."],
    [
      "no_counted_elements",
      "No cost element has both a budget and a linked baseline activity, so earned value cannot be worked out.",
    ],
  ] as const)("earned value reason when not shown (%s)", (reason, sentence) => {
    wrap(
      <EarnedValuePanel
        ev={{
          ...EV,
          shown: false,
          reason,
          pv: null,
          ev: null,
          ac: null,
          spi: null,
          cpi: null,
          bac: null,
          bac_source: null,
        }}
        currency="SAR"
      />,
    );
    expect(screen.getByTestId("ev-reason")).toHaveTextContent(sentence);
    expect(screen.queryByTestId("ev-pv")).toBeNull();
    expect(screen.queryByTestId("ev-spi")).toBeNull();
  });

  it("earned value reason in Arabic", () => {
    wrap(
      <EarnedValuePanel
        ev={{ ...EV, shown: false, reason: "no_baseline", pv: null, ev: null, ac: null }}
        currency="SAR"
      />,
      "ar",
    );
    expect(screen.getByTestId("ev-reason")).toHaveTextContent(ar.pmo.codes.no_baseline);
  });

  it("CPI says why it is not shown", () => {
    wrap(
      <EarnedValuePanel
        ev={{ ...EV, ac: "0.0000", cpi: null, cpi_reason: "no_actuals" }}
        currency="SAR"
      />,
    );
    expect(screen.getByTestId("ev-cpi")).toHaveTextContent("No actual cost up to the data date.");
    expect(screen.getByTestId("ev-spi")).toHaveTextContent("0.94");
  });

  it.each(["p6_cost_loading", "mixed"] as const)("BAC source in words (%s)", (source) => {
    wrap(<EarnedValuePanel ev={{ ...EV, bac_source: source }} currency="SAR" />, "ar");
    expect(screen.getByTestId("ev-bac")).toHaveTextContent(ar.pmo.ev.bacSources[source]);
  });

  it("earned value says what it left out, in words", () => {
    wrap(
      <EarnedValuePanel
        ev={{
          ...EV,
          activities_left_out: 3,
          elements_left_out: 1,
          not_in_baseline: 4,
          lines_left_out: {
            "actual_cost.no_project_amount": 2,
            "actual_cost.currency_mismatch": 1,
            "budget.currency_mismatch": 1,
          },
        }}
        currency="SAR"
      />,
    );
    const said = screen.getByTestId("ev-left-out");
    expect(said).toHaveTextContent(
      "3 linked activities are not in the latest update and are left out of PV and EV.",
    );
    expect(said).toHaveTextContent(
      "1 budget line of the linked elements is left out of BAC: it has no project-currency amount or is in another currency.",
    );
    expect(said).toHaveTextContent(
      "3 actual cost lines of the linked elements are left out of AC: they have no project-currency amount or are in another currency.",
    );
    expect(said).toHaveTextContent(
      "4 activities of the budgeted elements have no baseline dates and are left out.",
    );
    expect(said).toHaveTextContent(
      "1 linked cost element has no budget or no activity in the baseline and is left out.",
    );
  });

  it("earned value left-out words in Arabic keep the numbers", () => {
    wrap(
      <EarnedValuePanel
        ev={{
          ...EV,
          activities_left_out: 1,
          elements_left_out: 2,
          not_in_baseline: 7,
          lines_left_out: { "actual_cost.no_project_amount": 11, "budget.no_project_amount": 3 },
        }}
        currency="SAR"
      />,
      "ar",
    );
    const items = within(screen.getByTestId("ev-left-out"))
      .getAllByRole("listitem")
      .map((i) => i.textContent ?? "");
    // the "label: {count}." form keeps every number
    expect(items).toEqual([
      ar.pmo.ev.leftOut.activities.replace("{count}", "1"),
      ar.pmo.ev.leftOut.budgetLines.replace("{count}", "3"),
      ar.pmo.ev.leftOut.actualLines.replace("{count}", "11"),
      ar.pmo.ev.leftOut.elements.replace("{count}", "2"),
      ar.pmo.ev.leftOut.notInBaseline.replace("{count}", "7"),
    ]);
  });

  const notShown = (over: Partial<EarnedValue>): EarnedValue => ({
    ...EV,
    shown: false,
    pv: null,
    ev: null,
    ac: null,
    spi: null,
    cpi: null,
    bac: null,
    bac_source: null,
    elements_counted: 0,
    ...over,
  });

  it("not shown for no_budget: says the budget lines were left out for currency or amount", () => {
    wrap(
      <EarnedValuePanel
        ev={notShown({
          reason: "no_budget",
          elements_left_out: 2,
          lines_left_out: { "budget.currency_mismatch": 5, "budget.no_project_amount": 1 },
        })}
        currency="SAR"
      />,
    );
    expect(screen.getByTestId("ev-reason")).toHaveTextContent(en.pmo.codes.no_budget);
    expect(screen.getByTestId("ev-budget-left-out")).toHaveTextContent(
      "none has an amount in the project currency (the amount is missing or in another currency)",
    );
    const said = screen.getByTestId("ev-left-out");
    expect(said).toHaveTextContent(
      "6 budget lines of the linked elements are left out of BAC: they have no project-currency amount or are in another currency.",
    );
    expect(said).toHaveTextContent(
      "2 linked cost elements have no budget or no activity in the baseline and are left out.",
    );
    expect(screen.queryByTestId("ev-pv")).toBeNull();
  });

  it("not shown for no_budget with no budget line left out: no currency sentence", () => {
    wrap(<EarnedValuePanel ev={notShown({ reason: "no_budget" })} currency="SAR" />);
    expect(screen.getByTestId("ev-reason")).toHaveTextContent(en.pmo.codes.no_budget);
    expect(screen.queryByTestId("ev-budget-left-out")).toBeNull();
    expect(screen.queryByTestId("ev-left-out")).toBeNull();
  });

  it("not shown for no_counted_elements: says how many activities have no baseline dates", () => {
    wrap(
      <EarnedValuePanel
        ev={notShown({ reason: "no_counted_elements", elements_left_out: 3, not_in_baseline: 9 })}
        currency="SAR"
      />,
      "ar",
    );
    expect(screen.getByTestId("ev-reason")).toHaveTextContent(ar.pmo.codes.no_counted_elements);
    const items = within(screen.getByTestId("ev-left-out"))
      .getAllByRole("listitem")
      .map((i) => i.textContent);
    expect(items).toEqual([
      ar.pmo.ev.leftOut.elements.replace("{count}", "3"),
      ar.pmo.ev.leftOut.notInBaseline.replace("{count}", "9"),
    ]);
  });

  it("the page shows the cost with the contractor's words when the project cannot be read", async () => {
    vi.spyOn(pmoApi, "listProjects").mockResolvedValue([]);
    vi.spyOn(pmoApi, "listCostElements").mockResolvedValue(COST);
    vi.spyOn(pmoApi, "getEarnedValue").mockResolvedValue(EV);
    page();
    expect(await screen.findAllByTestId("cost-row")).toHaveLength(2);
    expect(headers()).toEqual(contractor);
  });

  it("the page shows earned value from the API", async () => {
    mockApi("contractor", COST, { ...EV, shown: false, reason: "no_links" });
    page();
    expect(await screen.findByTestId("ev-reason")).toHaveTextContent(en.pmo.codes.no_links);
  });

  it("element drill-down lists the lines", async () => {
    mockApi("employer");
    const lines = vi.spyOn(pmoApi, "listElementLines").mockResolvedValue({
      items: [line(), line({ id: "l2", flag: "currency_mismatch" })],
      total: 2,
    });
    const snapshot = vi.spyOn(pmoApi, "listElementSnapshotLines").mockResolvedValue({
      as_of: "2027-03-31",
      items: [
        {
          id: "s1",
          erp_ref: "WBS-1",
          budget_version: "V2",
          description: "Original budget",
          party: null,
          amount_project: "1000000.0000",
          project_currency: "SAR",
          amount_txn: null,
          txn_currency: null,
          flag: null,
        },
      ],
    });
    page();
    const rows = await screen.findAllByTestId("cost-row");
    await userEvent.click(within(rows[0]).getByRole("button", { name: "Lines of C-100" }));

    const panel = await screen.findByTestId("element-lines");
    expect(lines).toHaveBeenCalledWith("e1", "actual_cost", 0);
    const found = await within(panel).findAllByTestId("line-row");
    expect(found).toHaveLength(2);
    expect(found[0]).toHaveTextContent("DOC-77");
    expect(found[0]).toHaveTextContent("Ready-mix concrete");
    expect(found[0]).toHaveTextContent("Gulf Ready Mix");
    expect(found[0]).toHaveTextContent(formatDual("2027-02-14", "en"));
    expect(found[0]).toHaveTextContent(money("15000.0000"));
    expect(found[0]).toHaveTextContent(money("4000.0000", "en", "USD"));
    expect(found[1]).toHaveTextContent(en.pmo.flags.currency_mismatch);

    // the kind picker uses the role's words too
    const kind = within(panel).getByRole("combobox", { name: en.pmo.cost.lines.kind });
    expect(within(kind).getByRole("option", { name: "Billed to buyers" })).toBeInTheDocument();
    await userEvent.selectOptions(kind, "budget");
    await waitFor(() => expect(snapshot).toHaveBeenCalledWith("e1", "budget"));
    const budgetRows = await within(panel).findAllByTestId("line-row");
    expect(budgetRows).toHaveLength(1);
    expect(budgetRows[0]).toHaveTextContent("WBS-1");
    expect(budgetRows[0]).toHaveTextContent(money("1000000.0000"));
    expect(panel).toHaveTextContent(`Budget as of ${formatDual("2027-03-31", "en")}`);
  });
});
