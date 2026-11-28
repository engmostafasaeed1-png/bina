import type { LicenceStatusView, SeatsView } from "@/lib/licence-api";

export type LicenceSummaryFigures = {
  /** Seats in use, over every row of the seat usage. */
  used: number;
  /** Seats still free (a row over its limit has none, never a negative count). */
  free: number;
  /** Days from `today` to the licence's end date; negative once it has ended; null without one. */
  daysLeft: number | null;
  /** Modules the licence in force includes. */
  modulesOn: number;
};

const DAY_MS = 86_400_000;

/** Whole days from `from` to `to`, both `YYYY-MM-DD`, with no clock or time-zone shift. */
function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / DAY_MS);
}

/** The four figures of the licence screen; `today` is the company's day as `YYYY-MM-DD`. */
export function summariseLicence(
  licence: LicenceStatusView,
  seats: SeatsView,
  today: string,
): LicenceSummaryFigures {
  let used = 0;
  let free = 0;
  for (const u of seats.usage) {
    used += u.used;
    free += Math.max(0, u.allowed - u.used);
  }
  const current = licence.current;
  return {
    used,
    free,
    daysLeft: current ? daysBetween(today, current.ends_on) : null,
    modulesOn: current ? current.modules.length : 0,
  };
}
