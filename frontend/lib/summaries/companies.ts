import type { CompanyRow } from "@/lib/platform-api";

export const COMPANY_STATUSES = ["active", "ending", "ended"] as const;
export type CompanyStatus = (typeof COMPANY_STATUSES)[number];

/** The companies screen's filters in the address. */
export const COMPANY_FILTERS = {
  status: { kind: "enum", values: COMPANY_STATUSES },
  q: { kind: "text" },
} as const;

export type CompanyFilters = { status?: string; q?: string };

/** A licence that ends within this many days (counting the end day) is "ending". */
export const ENDING_DAYS = 30;

const DAY_MS = 86_400_000;

/** Whole days from `from` to `to`, both `YYYY-MM-DD`, with no clock or time-zone shift. */
function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / DAY_MS);
}

/**
 * Where a company's licence stands on `today` (`YYYY-MM-DD`): "ended" when the end date is
 * before today, "ending" within 30 days of today (today included), "active" otherwise; null
 * when there is no end date.
 */
export function companyStatus(row: CompanyRow, today: string): CompanyStatus | null {
  if (!row.licence_ends_on) return null;
  const left = daysBetween(today, row.licence_ends_on);
  if (left < 0) return "ended";
  return left <= ENDING_DAYS ? "ending" : "active";
}

/** The figures of the cards; `users` sums the rows whose user count is known. */
export function summariseCompanies(
  rows: readonly CompanyRow[],
  today: string,
): { total: number; ending: number; ended: number; users: number } {
  let ending = 0;
  let ended = 0;
  let users = 0;
  for (const r of rows) {
    const status = companyStatus(r, today);
    if (status === "ending") ending += 1;
    if (status === "ended") ended += 1;
    if (r.users !== null) users += r.users;
  }
  return { total: rows.length, ending, ended, users };
}

/**
 * The companies the filters keep. `skip` leaves the status filter out (its cards ignore it);
 * the search matches the company name, case-insensitively.
 */
export function filterCompanies(
  rows: readonly CompanyRow[],
  filters: CompanyFilters,
  today: string,
  skip?: "status",
): CompanyRow[] {
  const needle = (filters.q ?? "").trim().toLocaleLowerCase();
  return rows.filter((r) => {
    if (skip !== "status" && filters.status && companyStatus(r, today) !== filters.status) {
      return false;
    }
    return !needle || r.name.toLocaleLowerCase().includes(needle);
  });
}
