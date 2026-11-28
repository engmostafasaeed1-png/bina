import type { LicenceStatusView, SeatsView } from "@/lib/licence-api";

export type LicenceSummaryFigures = {
  /** Seats in use, over every row of the seat usage. */
  used: number;
  /** Seats still free (a row over its limit has none, never a negative count). */
  free: number;
  /** The backend's days to the licence's end date; negative once it has ended; null without one. */
  daysLeft: number | null;
  /** Modules the licence in force includes. */
  modulesOn: number;
};

/**
 * The four figures of the licence screen. The days left are the backend's (the company's day,
 * as the banner uses), never the browser's clock.
 */
export function summariseLicence(
  licence: LicenceStatusView,
  seats: SeatsView,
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
    daysLeft: current ? licence.days_left : null,
    modulesOn: current ? current.modules.length : 0,
  };
}
