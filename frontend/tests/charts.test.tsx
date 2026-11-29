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

beforeEach(() => window.localStorage.removeItem("manara.charts.hidden"));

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
    expect(within(chart).getAllByRole("button")).toHaveLength(1);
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
