import type { Provider } from "@/lib/platform-api";

export const PROVIDER_STATUSES = ["enabled", "disabled", "failing"] as const;
export type ProviderStatus = (typeof PROVIDER_STATUSES)[number];

/** The AI providers screen's filters in the address. */
export const PROVIDER_FILTERS = {
  status: { kind: "enum", values: PROVIDER_STATUSES },
  q: { kind: "text" },
} as const;

export type ProviderFilters = { status?: string; q?: string };

/** A current accuracy result did not pass (an old result, of another model or prompts, does not count). */
export function isFailing(p: Provider): boolean {
  return p.results.some((r) => r.current && !r.passed);
}

/** How many providers are on, and how many are failing. */
export function summariseProviders(list: readonly Provider[]): {
  enabled: number;
  failing: number;
} {
  let enabled = 0;
  let failing = 0;
  for (const p of list) {
    if (p.enabled) enabled += 1;
    if (isFailing(p)) failing += 1;
  }
  return { enabled, failing };
}

function inStatus(p: Provider, status: string): boolean {
  if (status === "enabled") return p.enabled;
  if (status === "disabled") return !p.enabled;
  return isFailing(p);
}

/**
 * The providers the filters keep. `skip` leaves the status filter out (its cards ignore it);
 * the search matches the name or the model, case-insensitively.
 */
export function filterProviders(
  list: readonly Provider[],
  filters: ProviderFilters,
  skip?: "status",
): Provider[] {
  const needle = (filters.q ?? "").trim().toLocaleLowerCase();
  return list.filter((p) => {
    if (skip !== "status" && filters.status && !inStatus(p, filters.status)) return false;
    if (!needle) return true;
    return (
      p.name.toLocaleLowerCase().includes(needle) || p.model.toLocaleLowerCase().includes(needle)
    );
  });
}
