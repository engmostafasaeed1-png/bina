import { isTheirs, type DeadlineView } from "@/lib/notices-api";

/** The Deadlines screen's filters in the address. `project` keeps the older `?project=` link. */
export const DEADLINE_FILTERS = {
  due: { kind: "enum", values: ["overdue", "7d", "30d"] },
  failed: { kind: "flag" },
  project: { kind: "text" },
  from: { kind: "date" },
  to: { kind: "date" },
  q: { kind: "text" },
} as const;

export type DeadlineFilters = {
  due?: string;
  failed?: string;
  project?: string;
  from?: string;
  to?: string;
  q?: string;
};

export type DueBand = "overdue" | "7d" | "30d";

/** Which band a row's days left fall in; the bands do not overlap. A received row has none. */
export function dueBand(row: DeadlineView): DueBand | null {
  const days = row.days_left;
  if (row.status === "received" || days === null || days === undefined) return null;
  if (days < 0) return "overdue";
  if (days <= 7) return "7d";
  if (days <= 30) return "30d";
  return null;
}

export type DeadlinesSummary = { overdue: number; d7: number; d30: number; failed: number };

/** The cards' figures for these rows: only the rows of one side (ours unless "theirs"). */
export function summariseDeadlines(
  rows: readonly DeadlineView[],
  side: "ours" | "theirs",
): DeadlinesSummary {
  const out: DeadlinesSummary = { overdue: 0, d7: 0, d30: 0, failed: 0 };
  for (const r of rows) {
    if (isTheirs(r) !== (side === "theirs")) continue;
    const band = dueBand(r);
    if (band === "overdue") out.overdue += 1;
    else if (band === "7d") out.d7 += 1;
    else if (band === "30d") out.d30 += 1;
    if ((r.failed_reminders ?? 0) > 0) out.failed += 1;
  }
  return out;
}

/**
 * The rows the filters keep. `skip` leaves one filter out (a card ignores its own); `matchesQ`
 * decides the search. The project is the list request's own, so it is not applied here.
 * `from`/`to` bound the due date, both days included; a row with no due date drops out of a range.
 */
export function filterDeadlines(
  rows: readonly DeadlineView[],
  filters: DeadlineFilters,
  matchesQ: (row: DeadlineView) => boolean,
  skip?: "due" | "failed",
): DeadlineView[] {
  const { due, failed, from, to } = filters;
  return rows.filter((r) => {
    if (skip !== "due" && due && dueBand(r) !== due) return false;
    if (skip !== "failed" && failed === "1" && !((r.failed_reminders ?? 0) > 0)) return false;
    if (from && (!r.due_date || r.due_date < from)) return false;
    if (to && (!r.due_date || r.due_date > to)) return false;
    return matchesQ(r);
  });
}
