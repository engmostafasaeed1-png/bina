import { describe, expect, it } from "vitest";

import type { ProjectOverview, Unavailable } from "@/lib/overview-api";
import type { EarnedValue } from "@/lib/pmo-api";
import {
  changeCounts,
  cpiOf,
  daysLate,
  lastImportAt,
  scheduleStatus,
  spiOf,
  theirNotices,
  toolFigure,
  waitingTotal,
} from "@/lib/project-overview";

const NL: Unavailable = { unavailable: "not_licensed" };
const NP: Unavailable = { unavailable: "not_permitted" };

const EV: EarnedValue = {
  shown: true,
  reason: null,
  data_date: "2027-03-01T08:00:00",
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

const view = (over: Partial<ProjectOverview> = {}): ProjectOverview => ({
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
      budget: "2000000",
      committed: "1500000",
      actual: "460000",
      supplier_invoiced: "300000",
      billed: "0",
      received: "0",
    },
    left_out: {},
    as_of: { budget: "2026-11-01", commitment: null },
  },
  deadlines: { overdue: 0, d7: 1, d14: 2, d30: 4 },
  watching: { running: 1, received: 2, late: 0 },
  correspondence: { awaiting_reply: 2, overdue: 0 },
  change_records: {
    by_status: [
      { status: "Pending", count: 3 },
      { status: "Approved", count: 1 },
      { status: null, count: 1 },
    ],
    approved: 1,
    value: [],
  },
  data_health: [
    { source: "p6_xer", last_import_at: "2026-11-20T09:00:00Z", skipped: 0 },
    { source: "erp", last_import_at: "2026-11-24T09:00:00Z", skipped: null },
    { source: "aconex", last_import_at: null, skipped: null },
  ],
  links: { proposed: 0, confirmed: 0 },
  ...over,
});

const NOTHING: Partial<ProjectOverview> = {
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
};

describe("daysLate", () => {
  it("is the latest finish minus the baseline in whole days", () => {
    expect(daysLate(view())).toBe(45);
    expect(scheduleStatus(view())).toEqual({ tone: "red", wordsKey: "late", days: 45 });
  });

  it("is unknown with one schedule update only", () => {
    const one = view({ finish_trend: [{ data_date: "2026-09-01", finish: "2027-02-24T17:00:00" }] });
    expect(daysLate(one)).toBeNull();
    // lateness unknown: the index alone speaks (0.91 is behind plan)
    expect(scheduleStatus(one)).toEqual({ tone: "red", wordsKey: "behindPlan" });
  });

  it("is unknown without a schedule, a baseline or a latest finish", () => {
    expect(daysLate(view({ finish_trend: [] }))).toBeNull();
    expect(daysLate(view({ baseline_finish: null }))).toBeNull();
    expect(daysLate(view({ finish_trend: NL }))).toBeNull();
    expect(daysLate(view({ baseline_finish: NL }))).toBeNull();
    const noFinish = view().finish_trend as { data_date: string; finish: string | null }[];
    expect(
      daysLate(view({ finish_trend: [noFinish[0], { data_date: "2026-10-01", finish: null }] })),
    ).toBeNull();
  });

  it("is negative when ahead and zero on the day, both on time with a healthy index", () => {
    const healthy = { ...EV, spi: "1.02" };
    const ahead = view({ baseline_finish: "2027-03-01T17:00:00", earned_value: healthy });
    expect(daysLate(ahead)).toBe(-5);
    expect(scheduleStatus(ahead)).toEqual({ tone: "green", wordsKey: "onTime" });
    const same = view({ baseline_finish: "2027-02-24T17:00:00", earned_value: healthy });
    expect(daysLate(same)).toBe(0);
    expect(scheduleStatus(same)).toEqual({ tone: "green", wordsKey: "onTime" });
    // a red index is never on time
    expect(scheduleStatus(view({ baseline_finish: "2027-03-01T17:00:00" }))).toEqual({
      tone: "red",
      wordsKey: "behindPlan",
    });
  });

  it("floors a part day as the backend does", () => {
    expect(daysLate(view({ baseline_finish: "2027-02-23T20:00:00" }))).toBe(0);
    expect(daysLate(view({ baseline_finish: "2027-02-24T20:00:00" }))).toBe(-1);
  });
});

describe("hero figures", () => {
  it("reads SPI, CPI and the other side's notices from the response", () => {
    expect(spiOf(view())).toBe("0.91");
    expect(cpiOf(view())).toBe("0.98");
    expect(theirNotices(view())).toBe(2);
  });

  it("gives no CPI to a viewer, whose cost is not permitted and whose cpi is null", () => {
    const viewer = view({ cost: NP, earned_value: { ...EV, cpi: null, ac: null, ev: null, pv: null, bac: null } });
    expect(cpiOf(viewer)).toBeNull();
    expect(spiOf(viewer)).toBe("0.91");
  });

  it("counts what waits on the user: overdue + 30-day deadlines, letters, records not approved", () => {
    // 0 + 4, 2, and 5 - 1
    expect(waitingTotal(view())).toBe(4 + 2 + 4);
    expect(waitingTotal(view({ deadlines: { overdue: 2, d7: 1, d14: 1, d30: 3 } }))).toBe(5 + 2 + 4);
  });

  it("counts only the parts that are available, and none when none is", () => {
    expect(waitingTotal(view({ deadlines: NL, correspondence: NL }))).toBe(4);
    expect(waitingTotal(view({ change_records: NL }))).toBe(6);
    expect(waitingTotal(view(NOTHING))).toBeNull();
    expect(theirNotices(view(NOTHING))).toBeNull();
    expect(spiOf(view(NOTHING))).toBeNull();
  });
});

describe("changeCounts", () => {
  it("is the total less the approved", () => {
    expect(changeCounts(view())).toEqual({ total: 5, open: 4, approved: 1 });
  });

  it("is zero open when every record is approved", () => {
    const all = view({
      change_records: { by_status: [{ status: "Approved", count: 6 }], approved: 6, value: [] },
    });
    expect(changeCounts(all)).toEqual({ total: 6, open: 0, approved: 6 });
    expect(toolFigure("change-records", all)).toEqual([
      { id: "open", count: 0 },
      { id: "approved", count: 6 },
    ]);
  });
});

describe("tile figures", () => {
  it("schedule: SPI with days late, on time, SPI alone, or nothing imported", () => {
    expect(toolFigure("schedule", view())).toEqual([
      { id: "spi", value: "0.91" },
      { id: "schedule", status: "late", days: 45 },
    ]);
    const healthy = { ...EV, spi: "1.02" };
    expect(
      toolFigure("schedule", view({ baseline_finish: "2027-03-01T17:00:00", earned_value: healthy })),
    ).toEqual([
      { id: "spi", value: "1.02" },
      { id: "schedule", status: "onTime", days: undefined },
    ]);
    // a red index with no lateness is behind plan, never on time
    expect(toolFigure("schedule", view({ baseline_finish: "2027-03-01T17:00:00" }))).toEqual([
      { id: "spi", value: "0.91" },
      { id: "schedule", status: "behindPlan", days: undefined },
    ]);
    const one = view({
      finish_trend: [{ data_date: "2026-09-01", finish: "2027-02-24T17:00:00" }],
      earned_value: healthy,
    });
    expect(toolFigure("schedule", one)).toEqual([{ id: "spi", value: "1.02" }]);
    expect(
      toolFigure("schedule", view({ finish_trend: [], baseline_finish: null, earned_value: { ...EV, spi: null } })),
    ).toEqual([{ id: "schedule", status: "noSchedule", days: undefined }]);
    expect(toolFigure("schedule", view(NOTHING))).toBeNull();
  });

  it("schedule: No schedule imported only for an empty trend", () => {
    const noEv = { ...EV, spi: null };
    expect(toolFigure("schedule", view({ finish_trend: [], earned_value: noEv }))).toEqual([
      { id: "schedule", status: "noSchedule", days: undefined },
    ]);
    // one update, no SPI: imported, no earned value yet
    const one = view({
      finish_trend: [{ data_date: "2026-09-01", finish: "2027-02-24T17:00:00" }],
      earned_value: noEv,
    });
    expect(toolFigure("schedule", one)).toEqual([
      { id: "schedule", status: "noEarnedValue", days: undefined },
    ]);
    // two updates: lateness alone, or on time alone
    expect(toolFigure("schedule", view({ earned_value: noEv }))).toEqual([
      { id: "schedule", status: "late", days: 45 },
    ]);
    expect(
      toolFigure("schedule", view({ earned_value: noEv, baseline_finish: "2027-03-01T17:00:00" })),
    ).toEqual([{ id: "schedule", status: "onTime", days: undefined }]);
  });

  it("cost: CPI, no cost data, and no line for a viewer", () => {
    expect(toolFigure("cost", view())).toEqual([{ id: "cpi", value: "0.98" }]);
    const empty = view({
      earned_value: { ...EV, cpi: null },
      cost: {
        currency: null,
        totals: { budget: "0", committed: "0", actual: "0", supplier_invoiced: "0", billed: "0", received: "0" },
        left_out: {},
        as_of: { budget: null, commitment: null },
      },
    });
    expect(toolFigure("cost", empty)).toEqual([{ id: "noCost" }]);
    expect(toolFigure("cost", view({ cost: NP }))).toBeNull();
    // there is cost data but no index yet: not "No cost data"
    expect(toolFigure("cost", view({ earned_value: { ...EV, cpi: null } }))).toEqual([{ id: "noCpi" }]);
    expect(toolFigure("cost", view({ earned_value: NL }))).toEqual([{ id: "noCpi" }]);
  });

  it("change records: open, plus approved when there are some, or none", () => {
    expect(toolFigure("change-records", view())).toEqual([
      { id: "open", count: 4 },
      { id: "approved", count: 1 },
    ]);
    const none = view({ change_records: { by_status: [], approved: 0, value: [] } });
    expect(toolFigure("change-records", none)).toEqual([{ id: "noChanges" }]);
    const noneApproved = view({
      change_records: { by_status: [{ status: "Pending", count: 3 }], approved: 0, value: [] },
    });
    expect(toolFigure("change-records", noneApproved)).toEqual([{ id: "open", count: 3 }]);
    expect(toolFigure("change-records", view(NOTHING))).toBeNull();
  });

  it("correspondence: waiting, with overdue when there are some, or nothing", () => {
    expect(toolFigure("correspondence", view())).toEqual([{ id: "awaiting", count: 2 }]);
    expect(
      toolFigure("correspondence", view({ correspondence: { awaiting_reply: 5, overdue: 2 } })),
    ).toEqual([
      { id: "awaiting", count: 5 },
      { id: "mailOverdue", count: 2 },
    ]);
    expect(
      toolFigure("correspondence", view({ correspondence: { awaiting_reply: 0, overdue: 0 } })),
    ).toEqual([{ id: "nothingWaiting" }]);
    expect(toolFigure("correspondence", view(NOTHING))).toBeNull();
  });

  it("deadlines: the most urgent non-zero bucket", () => {
    const d = (x: { overdue: number; d7: number; d14: number; d30: number }) =>
      toolFigure("deadlines", view({ deadlines: x }));
    expect(d({ overdue: 2, d7: 3, d14: 3, d30: 3 })).toEqual([{ id: "overdue", count: 2 }]);
    expect(d({ overdue: 0, d7: 1, d14: 2, d30: 4 })).toEqual([{ id: "due7", count: 1 }]);
    expect(d({ overdue: 0, d7: 0, d14: 2, d30: 4 })).toEqual([{ id: "due14", count: 2 }]);
    expect(d({ overdue: 0, d7: 0, d14: 0, d30: 4 })).toEqual([{ id: "due30", count: 4 }]);
    expect(d({ overdue: 0, d7: 0, d14: 0, d30: 0 })).toEqual([{ id: "nothingDue" }]);
    expect(toolFigure("deadlines", view(NOTHING))).toBeNull();
  });

  it("imports: the newest import, ignoring null dates, or nothing imported", () => {
    expect(lastImportAt(view())).toBe("2026-11-24T09:00:00Z");
    expect(toolFigure("imports", view())).toEqual([{ id: "lastImport", at: "2026-11-24T09:00:00Z" }]);
    expect(toolFigure("imports", view({ data_health: [] }))).toEqual([{ id: "neverImported" }]);
    expect(
      toolFigure(
        "imports",
        view({ data_health: [{ source: "erp", last_import_at: null, skipped: null }] }),
      ),
    ).toEqual([{ id: "neverImported" }]);
    expect(toolFigure("imports", view(NOTHING))).toBeNull();
  });

  it("settings shows the role; contract and overview show no figure", () => {
    expect(toolFigure("settings", view())).toEqual([{ id: "role", role: "employer" }]);
    expect(toolFigure("contract", view())).toBeNull();
    expect(toolFigure("overview", view())).toBeNull();
  });

  it("with every block unavailable, nothing shows a number", () => {
    const all = view(NOTHING);
    for (const tool of ["schedule", "cost", "change-records", "correspondence", "deadlines", "imports"] as const) {
      expect(toolFigure(tool, all)).toBeNull();
    }
    expect(scheduleStatus(all).tone).toBeNull();
    expect(waitingTotal(all)).toBeNull();
  });
});
