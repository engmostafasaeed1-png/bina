import { EntitlementsProvider } from "@/components/licence/EntitlementsProvider";
import {
  MODULE_KEYS,
  type Entitlements,
  type ModuleEntitlement,
  type ModuleKey,
} from "@/lib/entitlements";

/** A tenant on a full, active licence with a seat in every module. */
export function entitlements(
  over: Partial<Entitlements> = {},
  modules: Partial<Record<ModuleKey, Partial<ModuleEntitlement>>> = {},
): Entitlements {
  return {
    status: "active",
    days_left: 200,
    ends_on: "2027-12-31",
    grace_ends_on: null,
    read_only: false,
    seat_mode: "pooled",
    dev_licence: false,
    is_admin: false,
    is_platform_owner: false,
    sees_cost: true,
    modules: MODULE_KEYS.map((key) => ({
      key,
      licensed: true,
      readable: true,
      seated: true,
      needs_seat: false,
      ...modules[key],
    })),
    ...over,
  };
}

export const FULL_LICENCE = entitlements();

/** A viewer on the full licence: every module readable, no cost figures. */
export const VIEWER = entitlements({ sees_cost: false });

/** Wraps a render in a provider that already holds the entitlements (no fetch). */
export function withEntitlements(ui: React.ReactElement, ent: Entitlements = FULL_LICENCE) {
  return <EntitlementsProvider initial={ent}>{ui}</EntitlementsProvider>;
}
