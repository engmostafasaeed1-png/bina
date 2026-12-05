import { describe, expect, it } from "vitest";

import {
  attentionItems,
  daysUntil,
  dayTone,
  filterRows,
  kpiFigures,
  needsAttention,
  scheduleStatus,
  shownColumns,
  waitingLines,
  waitingParts,
  waitingSummary,
  waitingTotal,
} from "@/lib/portfolio";
import type { PortfolioRow, Unavailable } from "@/lib/overview-api";

const NL: Unavailable = { unavailable: "not_licensed" };
const NP: Unavailable = { unavailable: "not_permitted" };
const NOW = new Date(2026, 10, 27, 9, 0, 0); // 27 Nov 2026, local

const waiting = (over: Partial<PortfolioRow["waiting"]> = {}) => ({
  deadlines: 0,
  mail: 0,
  change_records: 0,
  deadlines_week: 0,
  next_due: null,
  ...over,
});

const row = (over: Partial<PortfolioRow> = {}): PortfolioRow => ({
  project_id: "p1",
  name: "Tower A",
  code: "TA",
  contract_role: "employer",
  spi: "1.02",
  cpi: "1.00",
  days_late: 0,
  has_schedule: true,
  theirs_received: 0,
  waiting: waiting(),
  ...over,
});

describe("daysUntil", () => {
  it("counts whole days from the local today", () => {
    expect(daysUntil("2026-11-27", NOW)).toBe(0);
    expect(daysUntil("2026-11-26", NOW)).toBe(-1);
    expect(daysUntil("2026-11-30", NOW)).toBe(3);
    expect(daysUntil("2027-11-27", NOW)).toBe(365);
  });
  it("ignores the time of day", () => {
    expect(daysUntil("2026-11-28", new Date(2026, 10, 27, 23, 59))).toBe(1);
  });
});

describe("dayTone", () => {
  it("is red when overdue or within 7 days, amber to 14, lapis after, grey without a date", () => {
    expect(dayTone(-2)).toBe("red");
    expect(dayTone(7)).toBe("red");
    expect(dayTone(8)).toBe("amber");
    expect(dayTone(14)).toBe("amber");
    expect(dayTone(15)).toBe("lapis");
    expect(dayTone(null)).toBe("grey");
  });
});

describe("kpiFigures", () => {
  it("counts projects, behind, over budget and waiting from the rows only", () => {
    const rows = [
      row({ days_late: 45, cpi: "0.94", waiting: waiting({ deadlines: 1, mail: 2 }) }),
      row({ project_id: "p2", name: "B", days_late: 0, cpi: "1.00" }),
      row({
        project_id: "p3",
        name: "C",
        days_late: -4,
        cpi: "1.10",
        waiting: waiting({ change_records: 1 }),
      }),
      row({ project_id: "p4", name: "D", spi: null, cpi: null, days_late: null }),
    ];
    const k = kpiFigures(rows);
    expect(k.projects).toBe(4);
    expect(k.behind.map((r) => r.name)).toEqual(["Tower A"]);
    expect(k.over.map((r) => r.name)).toEqual(["Tower A"]);
    expect(k.waiting).toBe(4);
    expect(k.developer).toBe(4);
    expect(k.contractor).toBe(0);
  });

  it("does not count 0, negative, null or unavailable days_late as behind, nor cpi 1.00 as over", () => {
    const rows = [
      row({ days_late: 0, cpi: "1.00" }),
      row({ days_late: -3, cpi: "1" }),
      row({ days_late: null, cpi: null }),
      row({ days_late: NL, cpi: NP }),
    ];
    const k = kpiFigures(rows);
    expect(k.behind).toEqual([]);
    expect(k.over).toEqual([]);
  });

  it("gives every figure as zero or empty when all rows are unavailable", () => {
    const rows = [row({ spi: NL, cpi: NP, days_late: NL, theirs_received: NL })];
    const k = kpiFigures(rows);
    expect(k.projects).toBe(1);
    expect(k.behind).toEqual([]);
    expect(k.over).toEqual([]);
    expect(k.waiting).toBe(0);
    expect(shownColumns(rows)).toEqual({
      schedule: false,
      cost: false,
      notices: false,
      escrow: false,
    });
  });

  it("splits developer side (employer, employer_agent) from contractor", () => {
    const k = kpiFigures([
      row({ contract_role: "employer" }),
      row({ contract_role: "employer_agent" }),
      row({ contract_role: "contractor" }),
    ]);
    expect([k.developer, k.contractor]).toEqual([2, 1]);
  });
});

describe("shownColumns", () => {
  it("keeps a column while any row has the value", () => {
    expect(shownColumns([row({ cpi: NP }), row({ cpi: "0.9" })]).cost).toBe(true);
    expect(shownColumns([row({ cpi: NP })]).cost).toBe(false);
    expect(shownColumns([row({ spi: null })]).schedule).toBe(true);
  });
});

describe("waiting", () => {
  it("totals deadlines, mail and change records", () => {
    expect(waitingTotal(waiting({ deadlines: 1, mail: 2, change_records: 3 }))).toBe(6);
  });

  it("gives the sentence parts without zeros, in order", () => {
    expect(waitingParts(waiting({ deadlines: 1, mail: 2, change_records: 1 }))).toEqual([
      { kind: "deadlines", count: 1 },
      { kind: "mail", count: 2 },
      { kind: "changes", count: 1 },
    ]);
    expect(waitingParts(waiting({ change_records: 2 }))).toEqual([{ kind: "changes", count: 2 }]);
  });

  it("lists projects with something waiting by next_due, no date last, at most the limit", () => {
    const rows = [
      row({ project_id: "none", waiting: waiting({ mail: 1 }) }),
      row({ project_id: "far", waiting: waiting({ deadlines: 1, next_due: "2026-12-20" }) }),
      row({ project_id: "late", waiting: waiting({ deadlines: 1, next_due: "2026-11-25" }) }),
      row({ project_id: "nothing" }),
      row({ project_id: "soon", waiting: waiting({ change_records: 1, next_due: "2026-11-30" }) }),
    ];
    expect(waitingLines(rows).map((r) => r.project_id)).toEqual(["late", "soon", "far", "none"]);
    expect(waitingLines(rows, 2).map((r) => r.project_id)).toEqual(["late", "soon"]);
  });

  it("summarises overdue, else the next due, else nothing", () => {
    const due = (d: string | null) => row({ waiting: waiting({ deadlines: 1, next_due: d }) });
    expect(waitingSummary([due("2026-11-25"), due("2026-11-20"), due("2026-12-01")], NOW)).toEqual({
      kind: "overdue",
      count: 2,
    });
    expect(waitingSummary([due("2026-11-30"), due("2026-12-05")], NOW)).toEqual({
      kind: "next",
      days: 3,
    });
    expect(waitingSummary([due("2026-11-27")], NOW)).toEqual({ kind: "next", days: 0 });
    expect(waitingSummary([due(null)], NOW)).toEqual({ kind: "none" });
    expect(waitingSummary([row()], NOW)).toEqual({ kind: "none" });
  });
});

describe("needsAttention and filterRows", () => {
  const red = row({ project_id: "red", spi: "0.91", days_late: 45 });
  const amber = row({ project_id: "amber", cpi: "0.97" });
  const wait = row({ project_id: "wait", waiting: waiting({ mail: 1 }) });
  const fine = row({ project_id: "fine" });
  const unknown = row({ project_id: "unk", spi: null, cpi: NP, days_late: NL });
  const rows = [red, amber, wait, fine, unknown];

  it("flags a red or amber index or a non-zero waiting total", () => {
    expect(rows.map(needsAttention)).toEqual([true, true, true, false, false]);
  });

  it("filters, keeping the API order", () => {
    expect(filterRows(rows, "all")).toEqual(rows);
    expect(filterRows(rows, "attention").map((r) => r.project_id)).toEqual([
      "red",
      "amber",
      "wait",
    ]);
    expect(filterRows(rows, "behind").map((r) => r.project_id)).toEqual(["red"]);
    expect(filterRows(rows, "over").map((r) => r.project_id)).toEqual(["amber"]);
  });
});

describe("attentionItems", () => {
  it("lists behind-schedule rows by days then over-budget rows by cpi, at most the limit", () => {
    const rows = [
      row({ project_id: "a", days_late: 10, cpi: "0.9" }),
      row({ project_id: "b", days_late: 45 }),
      row({ project_id: "c", cpi: "0.80" }),
      row({ project_id: "d", days_late: 1 }),
    ];
    expect(attentionItems(rows).map((i) => [i.kind, i.row.project_id])).toEqual([
      ["behind", "b"],
      ["behind", "a"],
      ["behind", "d"],
      ["over", "c"],
      ["over", "a"],
    ]);
    expect(attentionItems(rows, 2)).toHaveLength(2);
    expect(attentionItems([row()])).toEqual([]);
  });
});

describe("scheduleStatus", () => {
  const status = (spi: string, days_late: number | null) => scheduleStatus(row({ spi, days_late }));
  it.each([
    ["0.80", null, { tone: "red", wordsKey: "behindPlan" }],
    ["0.80", 0, { tone: "red", wordsKey: "behindPlan" }],
    ["0.97", -3, { tone: "amber", wordsKey: "slightlyBehind" }],
    ["1.02", 0, { tone: "green", wordsKey: "onTime" }],
    ["1.02", null, { tone: null, wordsKey: null }],
    ["0.91", 45, { tone: "red", wordsKey: "late", days: 45 }],
  ] as const)("spi %s, days_late %s", (spi, late, expected) => {
    expect(status(spi, late)).toEqual(expected);
  });
  it("reads a null SPI by the lateness and whether a schedule was imported", () => {
    expect(scheduleStatus(row({ spi: null, days_late: 12 }))).toEqual({
      tone: "red",
      wordsKey: "late",
      days: 12,
    });
    expect(scheduleStatus(row({ spi: null, days_late: null, has_schedule: true }))).toEqual({
      tone: null,
      wordsKey: "noEarnedValue",
    });
    expect(scheduleStatus(row({ spi: null, days_late: null, has_schedule: false }))).toEqual({
      tone: null,
      wordsKey: "noSchedule",
    });
    expect(scheduleStatus(row({ spi: NL, days_late: NL, has_schedule: NL }))).toEqual({
      tone: null,
      wordsKey: "noSchedule",
    });
  });
});
