import type { DutyView } from "@/lib/notices-api";

export type DutyStatus = DutyView["status"];

export const DUTY_STATUSES: readonly DutyStatus[] = ["proposed", "confirmed", "rejected"];

/** The contract register's filters in the address. */
export const REGISTER_FILTERS = {
  status: { kind: "enum", values: DUTY_STATUSES },
  q: { kind: "text" },
} as const;

export type RegisterFilters = { status?: string; q?: string };

/** How many duties are in each status. */
export function summariseRegister(duties: readonly DutyView[]): Record<DutyStatus, number> {
  const out: Record<DutyStatus, number> = { proposed: 0, confirmed: 0, rejected: 0 };
  for (const d of duties) out[d.status] += 1;
  return out;
}

/**
 * The duties the filters keep. `skip` leaves the status filter out (its cards ignore it); the
 * search matches the clause reference or the title, case-insensitively.
 */
export function filterDuties(
  duties: readonly DutyView[],
  filters: RegisterFilters,
  skip?: "status",
): DutyView[] {
  const needle = (filters.q ?? "").trim().toLocaleLowerCase();
  return duties.filter((d) => {
    if (skip !== "status" && filters.status && d.status !== filters.status) return false;
    if (!needle) return true;
    return (
      d.clause_ref.toLocaleLowerCase().includes(needle) ||
      d.title.toLocaleLowerCase().includes(needle)
    );
  });
}
