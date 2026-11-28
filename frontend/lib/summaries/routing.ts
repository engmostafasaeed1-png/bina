import type { Routing, RoutingPin } from "@/lib/platform-api";

/**
 * Jobs that have a primary provider (of the four), and companies pinned to a provider (one per
 * company, as the API lists them).
 */
export function summariseRouting(
  jobs: Routing["jobs"],
  pins: readonly RoutingPin[],
): { routedJobs: number; pinnedCompanies: number } {
  return {
    routedJobs: Object.values(jobs).filter((j) => j.primary_id !== null).length,
    pinnedCompanies: new Set(pins.map((p) => p.tenant_id)).size,
  };
}
