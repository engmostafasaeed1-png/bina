import type { ProjectTool } from "@/lib/nav";
import { isUnavailable, type ProjectOverview } from "@/lib/overview-api";

/**
 * What the project's Overview shows, worked out from one `ProjectOverview` response (nothing
 * is asked of the backend beyond it). Pure: the components only choose the words.
 */

const DAY_MS = 86_400_000;

/** A naive P6 timestamp or a date, as a UTC millisecond count (so a DST change adds no hour). */
function utcMs(value: string): number {
  return Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value.slice(0, 19)}Z`);
}

/**
 * Days the latest finish is past the baseline finish, in whole days (floored, as the backend's
 * portfolio table does). Null when it cannot be known: no schedule block, fewer than two
 * updates (the baseline is then the latest), or a missing date.
 */
export function daysLate(view: ProjectOverview): number | null {
  if (isUnavailable(view.finish_trend) || isUnavailable(view.baseline_finish)) return null;
  const trend = view.finish_trend;
  const latest = trend[trend.length - 1];
  if (trend.length < 2 || !latest?.finish || !view.baseline_finish) return null;
  const diff = utcMs(latest.finish) - utcMs(view.baseline_finish);
  return Number.isFinite(diff) ? Math.floor(diff / DAY_MS) : null;
}

/** The project's schedule index, null when unknown or not available. */
export function spiOf(view: ProjectOverview): string | null {
  return isUnavailable(view.earned_value) ? null : view.earned_value.spi;
}

/** The project's cost index, null when unknown; also null for a viewer (who sees no cost). */
export function cpiOf(view: ProjectOverview): string | null {
  if (isUnavailable(view.cost) || isUnavailable(view.earned_value)) return null;
  return view.earned_value.cpi;
}

/** Change records in total, not yet approved, and approved; null when the block is not available. */
export function changeCounts(
  view: ProjectOverview,
): { total: number; open: number; approved: number } | null {
  if (isUnavailable(view.change_records)) return null;
  const { by_status, approved } = view.change_records;
  const total = by_status.reduce((sum, s) => sum + s.count, 0);
  return { total, open: Math.max(0, total - approved), approved };
}

/**
 * What waits on the user: our overdue and coming deadlines (the 30-day window already holds the
 * shorter ones), letters awaiting a reply, and change records not yet approved. Only the blocks
 * that are available count; null when none is.
 */
export function waitingTotal(view: ProjectOverview): number | null {
  const parts: number[] = [];
  if (!isUnavailable(view.deadlines)) parts.push(view.deadlines.overdue + view.deadlines.d30);
  if (!isUnavailable(view.correspondence)) parts.push(view.correspondence.awaiting_reply);
  const changes = changeCounts(view);
  if (changes) parts.push(changes.open);
  return parts.length === 0 ? null : parts.reduce((a, b) => a + b, 0);
}

/** The other side's notices received; null when the block is not available. */
export function theirNotices(view: ProjectOverview): number | null {
  return isUnavailable(view.watching) ? null : view.watching.received;
}

export type StatusPill = { kind: "behind"; days: number } | { kind: "onSchedule" };

/** The schedule status for the hero: behind (with days), on schedule, or null when unknown. */
export function scheduleStatus(view: ProjectOverview): StatusPill | null {
  const late = daysLate(view);
  if (late === null) return null;
  return late > 0 ? { kind: "behind", days: late } : { kind: "onSchedule" };
}

/** A piece of a tile's figure line; the component writes it in the reader's language. */
export type FigurePart =
  | { id: "spi" | "cpi"; value: string }
  | {
      id:
        | "late"
        | "open"
        | "approved"
        | "awaiting"
        | "mailOverdue"
        | "overdue"
        | "due7"
        | "due14"
        | "due30";
      count: number;
    }
  | {
      id:
        | "onTime"
        | "noSchedule"
        | "noEarnedValue"
        | "noCpi"
        | "noCost"
        | "noChanges"
        | "nothingWaiting"
        | "nothingDue"
        | "neverImported";
    }
  | { id: "lastImport"; at: string }
  | { id: "role"; role: ProjectOverview["contract_role"] };

function scheduleFigure(view: ProjectOverview): FigurePart[] | null {
  if (isUnavailable(view.finish_trend)) return null;
  const spi = spiOf(view);
  const late = daysLate(view);
  const parts: FigurePart[] = [];
  if (spi !== null) parts.push({ id: "spi", value: spi });
  if (late !== null) parts.push(late > 0 ? { id: "late", count: late } : { id: "onTime" });
  if (parts.length > 0) return parts;
  // a schedule is there (one update, no earned value yet) unless no update was imported
  return [{ id: view.finish_trend.length === 0 ? "noSchedule" : "noEarnedValue" }];
}

function hasCostData(view: ProjectOverview): boolean {
  if (isUnavailable(view.cost)) return false;
  const { budget, actual } = view.cost.totals;
  return Number(budget) !== 0 || Number(actual) !== 0;
}

function costFigure(view: ProjectOverview): FigurePart[] | null {
  if (isUnavailable(view.cost)) return null; // a viewer sees no cost
  const cpi = cpiOf(view);
  if (cpi !== null) return [{ id: "cpi", value: cpi }];
  return [{ id: hasCostData(view) ? "noCpi" : "noCost" }];
}

function changesFigure(view: ProjectOverview): FigurePart[] | null {
  const c = changeCounts(view);
  if (!c) return null;
  if (c.total === 0) return [{ id: "noChanges" }];
  const parts: FigurePart[] = [{ id: "open", count: c.open }];
  if (c.approved > 0) parts.push({ id: "approved", count: c.approved });
  return parts;
}

function mailFigure(view: ProjectOverview): FigurePart[] | null {
  if (isUnavailable(view.correspondence)) return null;
  const { awaiting_reply, overdue } = view.correspondence;
  if (awaiting_reply === 0 && overdue === 0) return [{ id: "nothingWaiting" }];
  const parts: FigurePart[] = [];
  if (awaiting_reply > 0) parts.push({ id: "awaiting", count: awaiting_reply });
  if (overdue > 0) parts.push({ id: "mailOverdue", count: overdue });
  return parts;
}

function deadlinesFigure(view: ProjectOverview): FigurePart[] | null {
  if (isUnavailable(view.deadlines)) return null;
  const d = view.deadlines;
  if (d.overdue > 0) return [{ id: "overdue", count: d.overdue }];
  if (d.d7 > 0) return [{ id: "due7", count: d.d7 }];
  if (d.d14 > 0) return [{ id: "due14", count: d.d14 }];
  if (d.d30 > 0) return [{ id: "due30", count: d.d30 }];
  return [{ id: "nothingDue" }];
}

/** The newest `last_import_at` of the sources: null when nothing was imported, undefined when the block is not available. */
export function lastImportAt(view: ProjectOverview): string | null | undefined {
  if (isUnavailable(view.data_health)) return undefined;
  let best: string | null = null;
  let bestMs = -Infinity;
  for (const s of view.data_health) {
    const ms = s.last_import_at ? Date.parse(s.last_import_at) : NaN;
    if (Number.isFinite(ms) && ms > bestMs) {
      best = s.last_import_at;
      bestMs = ms;
    }
  }
  return best;
}

function importsFigure(view: ProjectOverview): FigurePart[] | null {
  const at = lastImportAt(view);
  if (at === undefined) return null;
  return [at === null ? { id: "neverImported" } : { id: "lastImport", at }];
}

/** The figure line of a project tool's tile; null when the tile has none to show. */
export function toolFigure(tool: ProjectTool, view: ProjectOverview): FigurePart[] | null {
  switch (tool) {
    case "schedule":
      return scheduleFigure(view);
    case "cost":
      return costFigure(view);
    case "change-records":
      return changesFigure(view);
    case "correspondence":
      return mailFigure(view);
    case "deadlines":
      return deadlinesFigure(view);
    case "imports":
      return importsFigure(view);
    case "settings":
      return [{ id: "role", role: view.contract_role }];
    default:
      return null;
  }
}

export type ToolGroup = {
  key: "controls" | "contract" | "data";
  accent: "lapis" | "brass" | "teal";
  tools: readonly ProjectTool[];
};

/** The tool tiles' groups, in the order the Overview shows them. */
export const TOOL_GROUPS: readonly ToolGroup[] = [
  { key: "controls", accent: "lapis", tools: ["schedule", "cost", "change-records"] },
  { key: "contract", accent: "brass", tools: ["contract", "correspondence", "deadlines"] },
  { key: "data", accent: "teal", tools: ["imports", "settings"] },
];
