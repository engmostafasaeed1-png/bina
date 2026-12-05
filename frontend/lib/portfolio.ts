import { isUnavailable, type PortfolioRow, type Waiting } from "@/lib/overview-api";
import {
  indexTone,
  scheduleStatus as sharedScheduleStatus,
  type ScheduleStatus,
  type Tone,
} from "@/lib/status";

/**
 * The Portfolio screen's derivations, from the rows of `GET /overview/portfolio/table` only.
 * Pure: "today" is always passed in. A figure that is null or unavailable is never a number:
 * it is neither "behind" nor "over budget", and is never counted as zero.
 */

export type TableFilter = "all" | "attention" | "week" | "behind" | "over";

type Figure = string | number | null | { unavailable: string };

/** A decimal string or number as a finite number; null for null, unavailable or junk. */
function numeric(value: Figure): number | null {
  if (value === null || typeof value === "object") return null;
  if (typeof value === "string" && value.trim() === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export const spiOf = (r: PortfolioRow): number | null => numeric(r.spi);
export const cpiOf = (r: PortfolioRow): number | null => numeric(r.cpi);
export const daysLateOf = (r: PortfolioRow): number | null => numeric(r.days_late);

export const isBehind = (r: PortfolioRow): boolean => (daysLateOf(r) ?? 0) > 0;
export const isOverBudget = (r: PortfolioRow): boolean => {
  const cpi = cpiOf(r);
  return cpi !== null && cpi < 1;
};

/** An index to two decimals ("0.9" gives "0.90"); "" when there is none. */
export function indexText(value: Figure): string {
  const n = numeric(value);
  return n === null ? "" : n.toFixed(2);
}

/** The index as the string `indexTone` reads (null for null or unavailable). */
export const indexString = (value: Figure): string | null =>
  typeof value === "string" ? value : null;

export const isDeveloperSide = (r: PortfolioRow): boolean => r.contract_role !== "contractor";

export const waitingTotal = (w: Waiting): number => w.deadlines + w.mail + w.change_records;

export type WaitingPart = { kind: "deadlines" | "mail" | "changes"; count: number };

/** The non-zero parts of what waits on the user, in the order they are said. */
export function waitingParts(w: Waiting): WaitingPart[] {
  const parts: WaitingPart[] = [
    { kind: "deadlines", count: w.deadlines },
    { kind: "mail", count: w.mail },
    { kind: "changes", count: w.change_records },
  ];
  return parts.filter((p) => p.count > 0);
}

/** Whole days from the local today to an ISO date (negative once it has passed). */
export function daysUntil(isoDate: string, now: Date): number {
  const [y, m, d] = isoDate.slice(0, 10).split("-").map(Number);
  const target = Date.UTC(y, m - 1, d);
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((target - today) / 86_400_000);
}

/** Overdue or within 7 days red, within 14 amber, later lapis, no date grey. */
export function dayTone(days: number | null): Tone {
  if (days === null) return "grey";
  if (days <= 7) return "red";
  if (days <= 14) return "amber";
  return "lapis";
}

export type Figures = {
  projects: number;
  developer: number;
  contractor: number;
  behind: PortfolioRow[];
  over: PortfolioRow[];
  waiting: number;
};

export function kpiFigures(rows: readonly PortfolioRow[]): Figures {
  const developer = rows.filter(isDeveloperSide).length;
  return {
    projects: rows.length,
    developer,
    contractor: rows.length - developer,
    behind: rows.filter(isBehind),
    over: rows.filter(isOverBudget),
    waiting: rows.reduce((sum, r) => sum + waitingTotal(r.waiting), 0),
  };
}

/** A column shows while at least one row has the value (it is hidden when none can). */
export function shownColumns(rows: readonly PortfolioRow[]) {
  return {
    schedule: rows.some((r) => !isUnavailable(r.spi)),
    cost: rows.some((r) => !isUnavailable(r.cpi)),
    notices: rows.some((r) => !isUnavailable(r.theirs_received)),
    escrow: rows.some((r) => !!r.escrow),
  };
}

/** Projects with something waiting, by `next_due` (no date last), at most `limit`. */
export function waitingLines(rows: readonly PortfolioRow[], limit = Infinity): PortfolioRow[] {
  return rows
    .filter((r) => waitingTotal(r.waiting) > 0)
    .map((r, i) => ({ r, i }))
    .sort((a, b) => {
      const x = a.r.waiting.next_due;
      const y = b.r.waiting.next_due;
      if (x === y) return a.i - b.i;
      if (x === null) return 1;
      if (y === null) return -1;
      return x < y ? -1 : 1;
    })
    .map(({ r }) => r)
    .slice(0, limit);
}

export type WaitingSummary =
  { kind: "overdue"; count: number } | { kind: "next"; days: number } | { kind: "none" };

/** The hint of the Waiting card: how many projects are overdue, else when the next is due. */
export function waitingSummary(rows: readonly PortfolioRow[], now: Date): WaitingSummary {
  const days = rows
    .filter((r) => waitingTotal(r.waiting) > 0 && r.waiting.next_due)
    .map((r) => daysUntil(r.waiting.next_due as string, now));
  const overdue = days.filter((d) => d < 0).length;
  if (overdue > 0) return { kind: "overdue", count: overdue };
  if (days.length > 0) return { kind: "next", days: Math.min(...days) };
  return { kind: "none" };
}

export function needsAttention(r: PortfolioRow): boolean {
  const schedule = scheduleStatus(r).tone;
  return (
    schedule === "red" ||
    schedule === "amber" ||
    indexTone(indexString(r.cpi)) !== "neutral" ||
    waitingTotal(r.waiting) > 0
  );
}

export function filterRows(rows: readonly PortfolioRow[], filter: TableFilter): PortfolioRow[] {
  switch (filter) {
    case "attention":
      return rows.filter(needsAttention);
    case "week":
      return rows.filter((r) => r.waiting.deadlines_week > 0);
    case "behind":
      return rows.filter(isBehind);
    case "over":
      return rows.filter(isOverBudget);
    default:
      return [...rows];
  }
}

/** The rows of our side (contractor, or developer = employer or its agent) whose name or code holds the search (both optional). */
export function scopeRows(
  rows: readonly PortfolioRow[],
  scope: { role?: string; q?: string },
): PortfolioRow[] {
  const needle = scope.q?.trim().toLocaleLowerCase() ?? "";
  return rows.filter(
    (r) =>
      (!scope.role || (scope.role === "contractor") === !isDeveloperSide(r)) &&
      (!needle ||
        r.name.toLocaleLowerCase().includes(needle) ||
        (r.code ?? "").toLocaleLowerCase().includes(needle)),
  );
}

/** Our deadlines due in the next seven days, across the rows. */
export const deadlinesThisWeek = (rows: readonly PortfolioRow[]): number =>
  rows.reduce((sum, r) => sum + r.waiting.deadlines_week, 0);

export type AttentionItem = { kind: "behind" | "over"; row: PortfolioRow };

/** Behind schedule (most days first), then over budget (lowest CPI first); at most `limit`. */
export function attentionItems(rows: readonly PortfolioRow[], limit = 5): AttentionItem[] {
  const behind = rows
    .filter(isBehind)
    .sort((a, b) => (daysLateOf(b) ?? 0) - (daysLateOf(a) ?? 0))
    .map((row): AttentionItem => ({ kind: "behind", row }));
  const over = rows
    .filter(isOverBudget)
    .sort((a, b) => (cpiOf(a) ?? 1) - (cpiOf(b) ?? 1))
    .map((row): AttentionItem => ({ kind: "over", row }));
  return [...behind, ...over].slice(0, limit);
}

/** The project's one schedule status (`scheduleStatus` of `lib/status`), from its row. */
export function scheduleStatus(r: PortfolioRow): ScheduleStatus {
  return sharedScheduleStatus({
    spi: indexString(r.spi),
    daysLate: daysLateOf(r),
    hasSchedule: r.has_schedule === true,
  });
}
