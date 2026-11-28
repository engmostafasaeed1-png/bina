/**
 * The schedule cases both screens must word and tint alike: the Portfolio's Schedule cell and
 * the project Overview's hero pill and Schedule tile. `words` is the status without the index.
 */
export type ScheduleCase = {
  name: string;
  spi: string | null;
  /** null: the lateness is unknown (one schedule update only, or none). */
  daysLate: number | null;
  hasSchedule: boolean;
  words: string;
  /** The pill's tint class; null when the status has no pill (a plain, muted line). */
  tint: "bg-tint-red" | "bg-tint-green" | null;
};

export const SCHEDULE_CASES: readonly ScheduleCase[] = [
  {
    name: "late, no index",
    spi: null,
    daysLate: 12,
    hasSchedule: true,
    words: "12 days late",
    tint: "bg-tint-red",
  },
  {
    name: "red index, on the day",
    spi: "0.80",
    daysLate: 0,
    hasSchedule: true,
    words: "behind plan",
    tint: "bg-tint-red",
  },
  {
    name: "healthy, on the day",
    spi: "1.02",
    daysLate: 0,
    hasSchedule: true,
    words: "on time",
    tint: "bg-tint-green",
  },
  {
    name: "imported, no earned value",
    spi: null,
    daysLate: null,
    hasSchedule: true,
    words: "Schedule imported · no earned value yet",
    tint: null,
  },
  {
    name: "no schedule",
    spi: null,
    daysLate: null,
    hasSchedule: false,
    words: "No schedule imported",
    tint: null,
  },
];
