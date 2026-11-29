import { fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CostSummary, shortMoney } from "@/components/pmo/CostSummary";
import { ScheduleSummary, daysBetween } from "@/components/pmo/ScheduleSummary";
import type { CostElementsView, CriticalPath, EarnedValue, ScheduleUpdate } from "@/lib/pmo-api";
import en from "@/messages/en.json";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

afterEach(() => window.history.replaceState(null, "", "/"));

const inEnglish = (ui: React.ReactNode) =>
  render(
    <NextIntlClientProvider locale="en" messages={en}>
      {ui}
    </NextIntlClientProvider>,
  );

const card = (label: string) =>
  screen.getByText(label, { selector: "div" }).closest("button, div.p-4") as HTMLElement;

describe("the schedule summary", () => {
  const update = (over: Partial<ScheduleUpdate>): ScheduleUpdate => ({
    id: "u",
    number: 1,
    data_date: "2027-01-01",
    finish_date: "2027-12-01",
    finish_change_days: null,
    is_baseline: false,
    activity_count: 120,
    critical_count: 9,
    import_id: "i",
    ...over,
  });
  const updates = [
    update({ id: "a", number: 1, is_baseline: true, finish_date: "2027-12-01" }),
    update({
      id: "b",
      number: 2,
      data_date: "2027-02-01",
      finish_date: "2027-12-15",
      finish_change_days: 14,
    }),
  ];
  const critical = {
    update: updates[1],
    statement_key: "critical_path_as_scheduled",
    activities: [
      { id: "1", driving_path: true, is_critical: true },
      { id: "2", driving_path: false, is_critical: true },
    ],
  } as unknown as CriticalPath;

  it("counts whole days between two dates", () => {
    expect(daysBetween("2027-12-01", "2027-12-15T00:00:00")).toBe(14);
    expect(daysBetween(null, "2027-12-15")).toBeNull();
  });

  it("shows the latest finish, how it moved, the slip on the baseline and the critical counts", () => {
    inEnglish(<ScheduleSummary updates={updates} critical={critical} />);
    const strip = within(screen.getByRole("region", { name: en.pmo.schedule.summary.label }));
    expect(
      strip.getByText(en.pmo.schedule.summary.ofUpdate.replace("{n}", "2")),
    ).toBeInTheDocument();
    expect(strip.getAllByText(/14 days later/)).toHaveLength(2); // since last, and on the baseline
    expect(card(en.pmo.schedule.summary.critical)).toHaveTextContent("9");
    expect(card(en.pmo.schedule.summary.driving)).toHaveTextContent("1");
  });

  it("drills into the critical path: a card filters it, a second click clears the filter", () => {
    const scroll = vi.fn();
    const target = document.createElement("div");
    target.id = "critical-path";
    target.scrollIntoView = scroll;
    document.body.append(target);
    inEnglish(<ScheduleSummary updates={updates} critical={critical} />);

    fireEvent.click(card(en.pmo.schedule.summary.driving));
    expect(window.location.search).toBe("?path=driving");
    expect(card(en.pmo.schedule.summary.driving)).toHaveAttribute("aria-pressed", "true");
    expect(scroll).toHaveBeenCalled();

    fireEvent.click(card(en.pmo.schedule.summary.critical));
    expect(window.location.search).toBe("?path=critical");
    fireEvent.click(card(en.pmo.schedule.summary.critical));
    expect(window.location.search).toBe("");
    target.remove();
  });

  it("says when there is no baseline yet", () => {
    inEnglish(<ScheduleSummary updates={[update({})]} critical={null} />);
    expect(screen.getByText(en.pmo.schedule.summary.noBaseline)).toBeInTheDocument();
    // Without a critical path, the critical card is a figure, not a button.
    expect(card(en.pmo.schedule.summary.critical).tagName).not.toBe("BUTTON");
  });
});

describe("the cost summary", () => {
  const view = {
    currency: "SAR",
    items: [],
    total: 2,
    totals: {
      budget: "1000000",
      committed: "400000",
      actual: "1250000",
      supplier_invoiced: "0",
      billed: "0",
      received: "0",
    },
    left_out: {},
    as_of: { budget: null, commitment: null },
  } as CostElementsView;

  it("writes amounts short", () => {
    expect(shortMoney("1250000", "SAR", "en")).toMatch(/SAR\s?1\.3M/);
    expect(shortMoney("950", null, "en")).toBe("950");
    expect(shortMoney("x", "SAR", "en")).toBe("x");
  });

  it("shows actual as a share of the budget, red over it, and jumps to the figures behind", () => {
    const scroll = vi.fn();
    for (const id of ["cost-elements", "earned-value"]) {
      const el = document.createElement("div");
      el.id = id;
      el.scrollIntoView = scroll;
      document.body.append(el);
    }
    const ev = { shown: true, spi: "0.92", cpi: "1.05" } as EarnedValue;
    inEnglish(<CostSummary view={view} ev={ev} role="contractor" />);
    expect(
      screen.getByText(en.pmo.cost.summary.ofBudget.replace("{share}", "125")),
    ).toBeInTheDocument();
    expect(card(en.pmo.cost.summary.indexes)).toHaveTextContent("0.92 / 1.05");
    // A jump, not a filter: no pressed state.
    expect(card(en.pmo.cost.columns.actual)).not.toHaveAttribute("aria-pressed");

    fireEvent.click(card(en.pmo.cost.columns.actual));
    fireEvent.click(card(en.pmo.cost.summary.indexes));
    expect(scroll).toHaveBeenCalledTimes(2);
    document.getElementById("cost-elements")?.remove();
    document.getElementById("earned-value")?.remove();
  });

  it("leaves out the indexes when earned value is not shown", () => {
    inEnglish(<CostSummary view={view} ev={{ shown: false } as EarnedValue} role="contractor" />);
    expect(screen.queryByText(en.pmo.cost.summary.indexes)).toBeNull();
  });
});
