import { fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { scheduleHealth, weakestFirst } from "@/components/overview/PortfolioCharts";
import {
  BarChart,
  ChartPanel,
  Gauge,
  MonthColumns,
  RingChart,
  cardsAsItems,
  countBy,
  monthBuckets,
} from "@/components/ui/Charts";
import {
  GroupedBars,
  Quadrant,
  StackedBars,
  TrendChart,
  ageBuckets,
  binCounts,
  quadrantOf,
  weekBuckets,
} from "@/components/ui/ChartsMore";
import { SummaryStrip } from "@/components/ui/SummaryStrip";
import type { PortfolioRow } from "@/lib/overview-api";
import en from "@/messages/en.json";
import ar from "@/messages/ar.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

beforeEach(() => {
  window.localStorage.removeItem("manara.charts.hidden");
  window.localStorage.removeItem("manara.charts.views");
});

const inEnglish = (ui: React.ReactNode) =>
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      {ui}
    </NextIntlClientProvider>,
  );

describe("chart figures", () => {
  it("counts rows per group, leaving out rows without one", () => {
    const counts = countBy(["a", "b", "a", null, ""], (x) => x);
    expect([...counts]).toEqual([
      ["a", 2],
      ["b", 1],
    ]);
  });

  it("puts dates in the last months, oldest first, and drops the rest", () => {
    const now = new Date("2026-11-29T10:00:00Z");
    const buckets = monthBuckets(
      [
        "2026-11-02T08:00:00Z",
        "2026-11-28",
        "2026-09-30T23:00:00Z",
        "2025-01-01",
        "nonsense",
        null,
      ],
      3,
      now,
    );
    expect(buckets).toEqual([
      { key: "2026-09", count: 1 },
      { key: "2026-10", count: 0 },
      { key: "2026-11", count: 2 },
    ]);
  });

  it("keeps only the cards with a count as chart items, with their filters", () => {
    const onToggle = vi.fn();
    const items = cardsAsItems([
      { key: "a", label: "A", value: 3, tone: "red", pressed: true, onToggle },
      { key: "b", label: "B", value: "SAR 1M", tone: "lapis" },
    ]);
    expect(items).toEqual([
      { key: "a", label: "A", value: 3, tone: "red", pressed: true, onSelect: onToggle },
    ]);
  });
});

describe("the charts", () => {
  it("draws bars that filter the list, and says so to screen readers", () => {
    const onSelect = vi.fn();
    inEnglish(
      <BarChart
        title="By status"
        items={[
          { key: "open", label: "Open", value: 4, tone: "amber", onSelect, pressed: false },
          { key: "done", label: "Done", value: 2, tone: "green", text: "two" },
        ]}
      />,
    );
    const chart = screen.getByRole("figure", { name: "By status" });
    const open = within(chart).getByRole("button", { name: /Open\s*4/ });
    expect(open).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(open);
    expect(onSelect).toHaveBeenCalledOnce();
    // A bar without a filter is a figure, not a button; its written figure wins.
    expect(within(chart).queryByRole("button", { name: /Done/ })).toBeNull();
    expect(chart).toHaveTextContent("two");
  });

  it("splits a ring into shares that add up, with the total in the middle", () => {
    const onSelect = vi.fn();
    inEnglish(
      <RingChart
        title="Reading"
        centre="letters"
        items={[
          { key: "a", label: "Read", value: 3, tone: "green", onSelect, pressed: true },
          { key: "b", label: "Failed", value: 1, tone: "red" },
        ]}
      />,
    );
    const chart = screen.getByRole("figure", { name: "Reading" });
    expect(chart).toHaveTextContent("4letters");
    expect(chart).toHaveTextContent("75%");
    expect(chart).toHaveTextContent("25%");
    const lengths = screen
      .getAllByTestId("ring-part")
      .map((c) => Number(c.getAttribute("stroke-dasharray")?.split(" ")[0]));
    expect(lengths).toEqual([75, 25]);
    fireEvent.click(within(chart).getByRole("button", { name: /Read/ }));
    expect(onSelect).toHaveBeenCalledOnce();
  });

  it("says when there is nothing to chart", () => {
    inEnglish(
      <RingChart title="Empty" items={[{ key: "a", label: "A", value: 0, tone: "red" }]} />,
    );
    expect(screen.getByText(en.charts.empty)).toBeInTheDocument();
    inEnglish(<MonthColumns title="Months" dates={[]} />);
    expect(screen.getAllByText(en.charts.empty)).toHaveLength(2);
  });

  it("draws a column per month with its count", () => {
    inEnglish(
      <MonthColumns
        title="Per month"
        months={2}
        now={new Date("2026-11-15T00:00:00Z")}
        dates={["2026-11-01", "2026-11-02", "2026-10-09"]}
      />,
    );
    const columns = screen.getAllByTestId("month-column");
    expect(columns.map((c) => c.textContent)).toEqual(["1Oct 26", "2Nov 26"]);
  });

  it("colours an index on its gauge as the cards do", () => {
    inEnglish(
      <>
        <Gauge label="SPI" value="0.92" />
        <Gauge label="CPI" value={null} />
      </>,
    );
    const [spi, cpi] = screen.getAllByTestId("gauge");
    expect(spi).toHaveTextContent("0.92SPI");
    expect(spi.querySelectorAll("path")[1]).toHaveAttribute("stroke", "var(--color-coral)");
    expect(cpi).toHaveTextContent("–CPI");
  });
});

describe("the chart panel", () => {
  it("folds away and remembers it for the screen", () => {
    const { unmount } = inEnglish(
      <ChartPanel screen="test">
        <p>inside</p>
      </ChartPanel>,
    );
    const hide = screen.getByRole("button", { name: en.charts.hide });
    expect(hide).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(hide);
    expect(screen.queryByText("inside")).toBeNull();
    expect(JSON.parse(window.localStorage.getItem("manara.charts.hidden") ?? "[]")).toEqual([
      "test",
    ]);
    unmount();

    inEnglish(
      <ChartPanel screen="test">
        <p>inside</p>
      </ChartPanel>,
    );
    const show = screen.getByRole("button", { name: en.charts.show });
    expect(show).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(show);
    expect(window.localStorage.getItem("manara.charts.hidden")).toBe("[]");
  });

  it("draws a summary strip's cards as a chart with the same filters", () => {
    const onToggle = vi.fn();
    inEnglish(
      <SummaryStrip
        label="Glance"
        cards={[
          { key: "total", label: "All", value: 5, tone: "grey" },
          { key: "open", label: "Open", value: 3, tone: "amber", pressed: false, onToggle },
        ]}
        charts={{ screen: "strip", title: "Open ones", kind: "bars", exclude: ["total"] }}
      />,
    );
    const chart = screen.getByRole("figure", { name: "Open ones" });
    expect(within(chart).queryByText("All")).toBeNull();
    fireEvent.click(within(chart).getByRole("button", { name: /Open/ }));
    expect(onToggle).toHaveBeenCalledOnce();
  });
});

describe("the portfolio's charts", () => {
  const row = (over: Partial<PortfolioRow>): PortfolioRow =>
    ({
      project_id: "p",
      name: "P",
      code: null,
      contract_role: "contractor",
      spi: null,
      cpi: null,
      days_late: null,
      has_schedule: true,
      theirs_received: 0,
      waiting: { deadlines: 0, mail: 0, change_records: 0 },
      ...over,
    }) as PortfolioRow;

  it("sorts the projects with an index, the weakest first", () => {
    const rows = [
      row({ project_id: "a", spi: "1.10" }),
      row({ project_id: "b", spi: "0.80" }),
      row({ project_id: "c", spi: null }),
    ];
    const ids = weakestFirst(rows, (r) => (r.spi ? Number(r.spi) : null)).map(
      (x) => x.row.project_id,
    );
    expect(ids).toEqual(["b", "a"]);
  });

  it("sorts the projects into late, behind plan, on time and without figures", () => {
    expect(
      scheduleHealth([
        row({ days_late: 5 }),
        row({ spi: "0.90" }),
        row({ spi: "0.97" }),
        row({ days_late: 0, spi: "1.02" }),
        row({ has_schedule: false }),
      ]),
    ).toEqual({ late: 1, behind: 2, onTime: 1, none: 1 });
  });
});

describe("the chart words", () => {
  it("are in both languages", () => {
    const keys = (o: object): string[] =>
      Object.entries(o).flatMap(([k, v]) =>
        typeof v === "object" ? keys(v).map((x) => `${k}.${x}`) : [k],
      );
    expect(keys(ar.charts).sort()).toEqual(keys(en.charts).sort());
  });
});

describe("chart views", () => {
  const items = [
    { key: "a", label: "Open", value: 3, tone: "amber" as const },
    { key: "b", label: "Closed", value: 1, tone: "green" as const },
  ];

  it("switches a chart to a ring, shares and a table, and remembers the choice", () => {
    const { unmount } = inEnglish(<BarChart title="Status" testId="status" items={items} />);
    const chart = () => screen.getByRole("figure", { name: "Status" });
    expect(within(chart()).getByRole("button", { name: en.charts.views.bars })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    fireEvent.click(within(chart()).getByRole("button", { name: en.charts.views.share }));
    expect(chart()).toHaveTextContent("75%");
    fireEvent.click(within(chart()).getByRole("button", { name: en.charts.views.table }));
    const table = within(chart()).getByTestId("chart-table");
    expect(within(table).getByRole("rowheader", { name: "Open" })).toBeInTheDocument();
    expect(table).toHaveTextContent("25%");
    unmount();

    inEnglish(<BarChart title="Status" testId="status" items={items} />);
    expect(within(chart()).getByTestId("chart-table")).toBeInTheDocument();
    fireEvent.click(within(chart()).getByRole("button", { name: en.charts.views.ring }));
    expect(screen.getAllByTestId("ring-part")).toHaveLength(2);
  });

  it("offers only bars and a table for figures that are not parts of a whole", () => {
    inEnglish(<BarChart title="SPI" items={items} additive={false} />);
    const chart = screen.getByRole("figure", { name: "SPI" });
    expect(within(chart).queryByRole("button", { name: en.charts.views.ring })).toBeNull();
    fireEvent.click(within(chart).getByRole("button", { name: en.charts.views.table }));
    expect(within(chart).queryByText(en.charts.table.share)).toBeNull();
  });
});

describe("bucket helpers", () => {
  const now = new Date("2026-11-30T09:00:00Z");

  it("puts dates in the weeks ahead, leaving out the past and the far future", () => {
    const counts = weekBuckets(
      ["2026-11-30", "2026-12-06T23:00:00Z", "2026-12-07", "2026-11-29", "2027-06-01", null],
      2,
      now,
    ).map((b) => b.count);
    expect(counts).toEqual([2, 1]);
  });

  it("ages past dates into bands", () => {
    expect(
      ageBuckets(["2026-11-30", "2026-11-23", "2026-11-01", "2026-06-01", "2027-01-01"], now),
    ).toEqual({
      d7: 2,
      d30: 1,
      d90: 0,
      older: 1,
    });
  });

  it("counts values into bins closed above", () => {
    expect(binCounts([-2, 0, 1, 5, 6, 30, null], [0, 5, 20])).toEqual([2, 2, 1, 1]);
  });

  it("puts a point in its quarter", () => {
    expect(quadrantOf({ x: 0.9, y: 0.8 })).toBe("both");
    expect(quadrantOf({ x: 0.9, y: 1.1 })).toBe("xOnly");
    expect(quadrantOf({ x: 1.1, y: 0.9 })).toBe("yOnly");
    expect(quadrantOf({ x: 1, y: 1 })).toBe("neither");
  });
});

describe("the new charts", () => {
  it("draws a trend per series, with the latest figure and a table for screen readers", () => {
    inEnglish(
      <TrendChart
        title="Per update"
        labels={["#1", "#2", "#3"]}
        series={[
          { key: "a", label: "All", tone: "lapis", values: [10, null, 14] },
          { key: "c", label: "Critical", tone: "red", values: [2, 3, 4] },
        ]}
      />,
    );
    expect(screen.getAllByTestId("trend-series")).toHaveLength(2);
    const chart = screen.getByRole("figure", { name: "Per update" });
    expect(chart).toHaveTextContent("All14");
    expect(within(chart).getByRole("table", { hidden: true })).toHaveTextContent("—");
  });

  it("a trend chart can scale its axis to the figures, and keeps the last label inside", () => {
    inEnglish(
      <TrendChart
        title="Ratios"
        labels={["Jan", "Feb", "Mar"]}
        series={[{ key: "s", label: "Steel", tone: "lapis", values: [1, 1.05, 1.1] }]}
        format={(v) => v.toFixed(2)}
        fitToData
      />,
    );
    const chart = screen.getByRole("figure", { name: "Ratios" });
    const axis = [...chart.querySelectorAll("svg text")].map((e) => e.textContent);
    expect(axis).toContain("0.99"); // 1.00 less a tenth of the spread, not 0
    expect(axis).not.toContain("0.00");
    const last = [...chart.querySelectorAll("svg text")].find((e) => e.textContent === "Mar");
    expect(last?.getAttribute("text-anchor")).toBe("end");
  });

  it("draws grouped bars per row, and stacked bars as counts, shares or a table", () => {
    inEnglish(
      <>
        <GroupedBars
          title="Budget and actual"
          series={[
            { key: "b", label: "Budget", tone: "lapis" },
            { key: "a", label: "Actual", tone: "green" },
          ]}
          rows={[{ key: "r", label: "Concrete", values: [100, 80] }]}
        />
        <StackedBars
          title="Per month"
          series={[
            { key: "x", label: "Read", tone: "green" },
            { key: "y", label: "Failed", tone: "red", onSelect: () => {}, pressed: false },
          ]}
          rows={[
            { key: "m1", label: "Oct", values: [3, 1] },
            { key: "m2", label: "Nov", values: [1, 0] },
          ]}
        />
      </>,
    );
    expect(screen.getByTestId("group-row")).toHaveTextContent("Budget: 100");
    const stacked = screen.getByRole("figure", { name: "Per month" });
    expect(within(stacked).getAllByTestId("stack-row")[0]).toHaveTextContent("Oct4");
    expect(within(stacked).getByRole("button", { name: "Failed" })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    fireEvent.click(within(stacked).getByRole("button", { name: en.charts.views.table }));
    expect(within(stacked).getByTestId("chart-table")).toHaveTextContent("Oct314");
  });

  it("places projects on the quadrant and counts each quarter", () => {
    const onSelect = vi.fn();
    inEnglish(
      <Quadrant
        title="SPI and CPI"
        xLabel="SPI"
        yLabel="CPI"
        words={{ both: "Both", xOnly: "Late", yOnly: "Over", neither: "Fine" }}
        points={[
          { key: "a", label: "A", x: 0.8, y: 0.9, onSelect },
          { key: "b", label: "B", x: 1.2, y: 1.1 },
          { key: "c", label: "C", x: 3, y: 0.2 },
        ]}
      />,
    );
    const chart = screen.getByRole("figure", { name: "SPI and CPI" });
    expect(chart).toHaveTextContent("Both1");
    expect(chart).toHaveTextContent("Over1");
    expect(chart).toHaveTextContent("Fine1");
    fireEvent.click(screen.getAllByTestId("quadrant-point")[0]);
    expect(onSelect).toHaveBeenCalledOnce();
  });
});
