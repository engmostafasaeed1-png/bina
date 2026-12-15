import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";

import PmoSchedulePage from "@/app/[locale]/(portal)/projects/[id]/schedule/page";
import { CriticalPath as CriticalPathTable } from "@/components/pmo/CriticalPath";
import { FinishTrend, POINT_STEP } from "@/components/pmo/FinishTrend";
import { ApiError } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import type { Entitlements } from "@/lib/entitlements";
import { formatDual } from "@/lib/hijri";
import {
  pmoApi,
  type ActivityView,
  type CriticalPath,
  type ScheduleUpdate,
  type TrendPoint,
} from "@/lib/pmo-api";
import ar from "@/messages/ar.json";
import en from "@/messages/en.json";

import { entitlements, withEntitlements } from "./helpers/entitlements";

vi.mock("@/i18n/navigation", () => ({
  Link: ({ href, children, ...rest }: React.ComponentProps<"a">) => (
    <a href={href as string} {...rest}>
      {children}
    </a>
  ),
  usePathname: () => "/projects/p1/schedule",
}));
vi.mock("@/lib/auth", () => ({
  getAccessToken: vi.fn(async () => "test-token"),
  signIn: vi.fn(async () => {}),
}));

type Locale = "en" | "ar";

function wrap(ui: React.ReactElement, locale: Locale = "en", ent?: Entitlements) {
  return render(
    <NextIntlClientProvider locale={locale} messages={locale === "ar" ? ar : en}>
      {withEntitlements(ui, ent)}
    </NextIntlClientProvider>,
  );
}

/** An unsigned JWT carrying Keycloak realm roles; the UI only reads the payload. */
function tokenWithRoles(...roles: string[]): string {
  const part = (value: object) =>
    btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${part({ alg: "none" })}.${part({ realm_access: { roles } })}.sig`;
}

const signedInAs = (...roles: string[]) =>
  vi.mocked(getAccessToken).mockImplementation(async () => tokenWithRoles(...roles));

/** Waits until the role lookup has settled, so an absent control is absent because of it. */
async function rolesSettled() {
  await waitFor(() => expect(getAccessToken).toHaveBeenCalled());
  await vi.mocked(getAccessToken).mock.results[0]?.value;
  await act(async () => new Promise((r) => setTimeout(r, 0)));
}

/** A thenable React reads synchronously, so the page does not suspend. */
function params<T extends object>(value: T): Promise<T> {
  return Object.assign(Promise.resolve(value), { status: "fulfilled", value });
}

const update = (over: Partial<ScheduleUpdate> = {}): ScheduleUpdate => ({
  id: "u1",
  number: 1,
  data_date: "2027-01-04T00:00:00",
  finish_date: "2027-12-20T17:00:00",
  finish_change_days: null,
  is_baseline: false,
  activity_count: 320,
  critical_count: 41,
  import_id: "imp-1",
  ...over,
});

// The API sends them by data date; these come out of order to show the screen keeps that order.
const UPDATES: ScheduleUpdate[] = [
  update({
    id: "u3",
    number: 3,
    data_date: "2027-03-01T00:00:00",
    finish_date: "2027-12-29T17:00:00",
    finish_change_days: 0,
  }),
  update({ id: "u1", is_baseline: true }),
  update({
    id: "u2",
    number: 2,
    data_date: "2027-02-01T00:00:00",
    finish_date: "2027-12-29T17:00:00",
    finish_change_days: 9,
  }),
  update({
    id: "u4",
    number: 4,
    data_date: "2027-04-05T00:00:00",
    finish_date: "2027-12-28T17:00:00",
    finish_change_days: -1,
  }),
];

const TREND: TrendPoint[] = [...UPDATES]
  .sort((a, b) => a.number - b.number)
  .map((u) => ({
    number: u.number,
    data_date: u.data_date,
    finish_date: u.finish_date,
    baseline_finish_date: "2027-12-20T17:00:00",
  }));

const activity = (over: Partial<ActivityView> = {}): ActivityView => ({
  id: "a1",
  code: "A1010",
  name: "Pour level 3 slab",
  status: "TK_Active",
  total_float_days: 2.5,
  is_critical: true,
  driving_path: true,
  early_start: "2027-04-06T08:00:00",
  early_finish: "2027-04-20T17:00:00",
  ...over,
});

const CRITICAL: CriticalPath = {
  update: UPDATES[3],
  statement_key: "critical_path_as_scheduled",
  activities: [
    activity(),
    activity({
      id: "a2",
      code: "A1020",
      name: "Strip formwork",
      driving_path: false,
      total_float_days: 1,
    }),
  ],
};

function mockApi(critical: CriticalPath | null = CRITICAL) {
  const list = vi.spyOn(pmoApi, "listScheduleUpdates").mockResolvedValue(UPDATES);
  vi.spyOn(pmoApi, "getScheduleTrend").mockResolvedValue(TREND);
  vi.spyOn(pmoApi, "getCriticalPath").mockImplementation(async () => {
    if (!critical) throw new ApiError(404, "No schedule update.", "no_schedule_update");
    return critical;
  });
  return list;
}

const page = (locale: Locale = "en", ent?: Entitlements) =>
  wrap(<PmoSchedulePage params={params({ id: "p1" })} />, locale, ent);

afterEach(() => {
  vi.restoreAllMocks();
  vi.mocked(getAccessToken).mockReset();
});

describe("PMO schedule", () => {
  it("has one h1, and every table in the page carries a caption", async () => {
    signedInAs("viewer");
    mockApi();
    page();
    await screen.findAllByTestId("update-row");
    await screen.findAllByTestId("critical-row");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings).toEqual([
      en.pmo.schedule.title,
      en.pmo.schedule.trend.title,
      en.pmo.schedule.critical.title,
    ]);
    const tables = screen.getAllByRole("table");
    expect(tables).toHaveLength(3);
    for (const table of tables) expect(table.querySelector("caption")?.textContent).toBeTruthy();
    expect(screen.getByRole("table", { name: en.pmo.schedule.tableCaption })).toBeInTheDocument();
    expect(
      screen.getByRole("table", { name: en.pmo.schedule.critical.tableCaption }),
    ).toBeInTheDocument();
  });

  it("updates sorted by data date with dual dates", async () => {
    signedInAs("viewer");
    mockApi();
    page();
    const rows = await screen.findAllByTestId("update-row");
    expect(rows.map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual([
      "1",
      "2",
      "3",
      "4",
    ]);
    expect(rows[0]).toHaveTextContent(formatDual("2027-01-04", "en"));
    expect(rows[0]).toHaveTextContent(formatDual("2027-12-20", "en"));
    expect(rows[0]).toHaveTextContent("320");
    expect(rows[0]).toHaveTextContent("41");
    expect(within(rows[0]).getByTestId("baseline-badge")).toHaveTextContent(
      en.pmo.schedule.baselineBadge,
    );
    expect(within(rows[1]).queryByTestId("baseline-badge")).toBeNull();
  });

  it("finish change words", async () => {
    signedInAs("viewer");
    mockApi();
    page();
    const rows = await screen.findAllByTestId("update-row");
    expect(rows.map((r) => within(r).getByTestId("finish-change").textContent)).toEqual([
      en.pmo.schedule.notCompared,
      "9 days later",
      en.pmo.schedule.noChange,
      "1 day earlier",
    ]);
  });

  it("finish change words in Arabic", async () => {
    signedInAs("viewer");
    mockApi();
    page("ar");
    const rows = await screen.findAllByTestId("update-row");
    expect(rows.map((r) => within(r).getByTestId("finish-change").textContent)).toEqual([
      ar.pmo.schedule.notCompared,
      "تأخير 9 أيام",
      ar.pmo.schedule.noChange,
      "تبكير يوم واحد",
    ]);
  });

  it("critical path shows statement with update number", async () => {
    signedInAs("viewer");
    mockApi();
    page();
    const statement = await screen.findByTestId("critical-statement");
    expect(statement).toHaveTextContent(
      `Critical path as scheduled by P6 in update 4 (data date ${formatDual("2027-04-05", "en")}). ProjectPulse 3D AI does not recalculate the schedule.`,
    );
    const rows = screen.getAllByTestId("critical-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent("A1010");
    expect(rows[0]).toHaveTextContent("Pour level 3 slab");
    expect(rows[0]).toHaveTextContent(formatDual("2027-04-06", "en"));
    expect(rows[0]).toHaveTextContent(formatDual("2027-04-20", "en"));
    expect(rows[0]).toHaveTextContent("2.5 days");
    expect(within(rows[1]).getAllByRole("cell")[4].textContent).toBe("1 day");
    expect(within(rows[0]).getByTestId("driving-badge")).toHaveTextContent("Driving path");
    expect(within(rows[1]).queryByTestId("driving-badge")).toBeNull();
  });

  const FLOATS = [-1, -2, 0, 1, 2, 2.5, 11];
  const floatCells = () =>
    screen.getAllByTestId("critical-row").map((r) => within(r).getAllByRole("cell")[4].textContent);
  const withFloats = (): CriticalPath => ({
    ...CRITICAL,
    activities: FLOATS.map((f, i) => activity({ id: `f${i}`, total_float_days: f })),
  });

  it("float days keep the signed number in every plural form (en)", () => {
    wrap(<CriticalPathTable data={withFloats()} />);
    const n = new Intl.NumberFormat("en-u-nu-latn", { maximumFractionDigits: 1 });
    expect(floatCells()).toEqual([
      `${n.format(-1)} day`,
      `${n.format(-2)} days`,
      "0 days",
      "1 day",
      "2 days",
      "2.5 days",
      "11 days",
    ]);
  });

  it("float days keep the signed number in every plural form (ar)", () => {
    wrap(<CriticalPathTable data={withFloats()} />, "ar");
    const n = new Intl.NumberFormat("ar-u-nu-latn", { maximumFractionDigits: 1 });
    const cells = floatCells();
    expect(cells).toEqual([
      `${n.format(-1)} يوم`,
      `${n.format(-2)} يوم`,
      `${n.format(0)} يوم`,
      `${n.format(1)} يوم`,
      `${n.format(2)} يوم`,
      `${n.format(2.5)} يوم`,
      `${n.format(11)} يومًا`,
    ]);
    // the minus sign is never lost
    expect(cells[0]).toContain("-1");
    expect(cells[1]).toContain("-2");
  });

  it("shows no critical path and says so when there is no update", async () => {
    signedInAs("viewer");
    vi.spyOn(pmoApi, "listScheduleUpdates").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getScheduleTrend").mockResolvedValue([]);
    vi.spyOn(pmoApi, "getCriticalPath").mockRejectedValue(
      new ApiError(404, "No schedule update.", "no_schedule_update"),
    );
    page();
    expect(await screen.findByText(en.pmo.schedule.empty)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByTestId("critical-statement")).toBeNull();
    expect(screen.queryByTestId("finish-trend")).toBeNull();
  });

  it("trend has a text table", () => {
    wrap(<FinishTrend points={TREND} />);
    expect(screen.getByRole("img", { name: en.pmo.schedule.trend.chartLabel })).toBeInTheDocument();
    expect(screen.getAllByTestId("trend-point")).toHaveLength(4);
    expect(screen.getByTestId("baseline-line")).toBeInTheDocument();
    // every point is labelled with its date
    const points = screen.getAllByTestId("trend-point");
    expect(points[1]).toHaveTextContent(formatDual("2027-12-29", "en").split(" (")[0]);

    const table = screen.getByRole("table", { name: en.pmo.schedule.trend.tableCaption });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(4);
    expect(rows[0]).toHaveTextContent(formatDual("2027-01-04", "en"));
    expect(rows[0]).toHaveTextContent(formatDual("2027-12-20", "en"));
    expect(rows[3]).toHaveTextContent(formatDual("2027-12-28", "en"));
  });

  it.each<[string, string[], Entitlements | undefined]>([
    ["viewer", ["viewer"], undefined],
    [
      "unseated project user (per-module seats)",
      ["project_user"],
      entitlements({ seat_mode: "per_module" }, { pmo: { seated: false, needs_seat: true } }),
    ],
    [
      "project user on a read-only licence",
      ["project_user"],
      entitlements({ read_only: true, status: "read_only" }),
    ],
  ])("the baseline toggle is hidden (%s)", async (_name, roles, ent) => {
    signedInAs(...roles);
    mockApi();
    page("en", ent);
    await screen.findAllByTestId("update-row");
    await rolesSettled();
    expect(screen.queryByRole("button", { name: en.pmo.schedule.makeBaseline })).toBeNull();
    expect(screen.queryByRole("button", { name: en.pmo.schedule.clearBaseline })).toBeNull();
  });

  it("makes an update the baseline and reloads the screen", async () => {
    signedInAs("project_user");
    const list = mockApi();
    const save = vi
      .spyOn(pmoApi, "setBaseline")
      .mockResolvedValue(update({ id: "u3", is_baseline: true }));
    page();
    const rows = await screen.findAllByTestId("update-row");
    await rolesSettled();
    expect(within(rows[0]).getByRole("button")).toHaveTextContent(en.pmo.schedule.clearBaseline);
    await userEvent.click(
      within(rows[2]).getByRole("button", { name: en.pmo.schedule.makeBaseline }),
    );
    expect(save).toHaveBeenCalledWith("u3", true);
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2));
  });

  it("arabic layout is rtl", async () => {
    signedInAs("viewer");
    mockApi();
    page("ar");
    const trend = await screen.findByTestId("finish-trend");
    expect(trend).toHaveAttribute("dir", "rtl");
    // the first update is on the right
    const xs = screen.getAllByTestId("trend-point").map((p) => Number(p.dataset.x));
    expect(xs[0]).toBeGreaterThan(xs[3]);
    expect(screen.getByTestId("critical-statement")).toHaveTextContent(
      `المسار الحرج كما جدولته P6 في التحديث 4 (تاريخ البيانات ${formatDual("2027-04-05", "ar")}). لا يعيد ProjectPulse 3D AI حساب الجدول.`,
    );
    expect(screen.getAllByTestId("update-row")[0]).toHaveTextContent(
      formatDual("2027-01-04", "ar"),
    );
  });

  it.each(["en", "ar"] as const)(
    "labels of 15 updates do not meet: the chart grows and scrolls (%s)",
    (locale) => {
      const many: TrendPoint[] = Array.from({ length: 15 }, (_, i) => ({
        number: i + 1,
        data_date: `2027-${String((i % 12) + 1).padStart(2, "0")}-01T00:00:00`,
        // close finish dates put the labels at almost the same height
        finish_date: `2028-06-${String(10 + (i % 3)).padStart(2, "0")}T17:00:00`,
        baseline_finish_date: "2028-06-10T17:00:00",
      }));
      const messages = locale === "ar" ? ar : en;
      wrap(<FinishTrend points={many} />, locale);
      const points = screen.getAllByTestId("trend-point");
      expect(points).toHaveLength(15);
      const xs = points.map((p) => Number(p.dataset.x)).sort((a, b) => a - b);
      for (let i = 1; i < xs.length; i++) {
        expect(xs[i] - xs[i - 1]).toBeGreaterThanOrEqual(POINT_STEP);
      }
      // the chart keeps its real width, so the box around it scrolls instead of squeezing it
      const svg = screen.getByRole("img", { name: messages.pmo.schedule.trend.chartLabel });
      expect(Number(svg.getAttribute("width"))).toBeGreaterThanOrEqual(14 * POINT_STEP);
      // the baseline label is a legend outside the chart, clear of every point
      const legend = screen.getByTestId("baseline-legend");
      expect(legend).toHaveTextContent(messages.pmo.schedule.trend.baselineFinish);
      expect(svg).not.toContainElement(legend);
      expect(svg.querySelectorAll("text")).toHaveLength(15 * 1 + 15); // point labels + numbers
    },
  );

  it("the trend runs left to right in English", () => {
    wrap(<FinishTrend points={TREND} />);
    expect(screen.getByTestId("finish-trend")).toHaveAttribute("dir", "ltr");
    const xs = screen.getAllByTestId("trend-point").map((p) => Number(p.dataset.x));
    expect(xs[0]).toBeLessThan(xs[3]);
  });
});
