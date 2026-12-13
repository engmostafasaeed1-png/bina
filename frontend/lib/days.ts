/**
 * Calendar days (`YYYY-MM-DD`) without a clock: the day helpers the screens share. Which day a
 * screen counts from is its own choice and stays explicit at the call: the browser's day
 * (`localDay`) or the company's day, which the backend sends as a date.
 */

export const DAY_MS = 86_400_000;

/** The browser's calendar day of `d` (today by default), `YYYY-MM-DD`. */
export function localDay(d: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/**
 * Whole days from `from` to `to` (dates `YYYY-MM-DD`, or anything that starts with one; only the
 * day is read), with no clock or time-zone shift: negative when `to` is before `from`, NaN when
 * either is not a date.
 */
export function daysBetween(from: string, to: string): number {
  const ms =
    Date.parse(`${to.slice(0, 10)}T00:00:00Z`) - Date.parse(`${from.slice(0, 10)}T00:00:00Z`);
  return Math.round(ms / DAY_MS);
}
