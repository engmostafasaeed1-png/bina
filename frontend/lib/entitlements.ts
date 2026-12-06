import { request } from "@/lib/api";

/** Module keys of the licence catalogue (backend `app/licensing/catalogue.py`). */
export const MODULE_KEYS = [
  "notices_claims",
  "tender_analysis",
  "contract_risk",
  "quote_levelling",
  "pmo",
  "offplan_escrow",
  "price_escalation",
] as const;
export type ModuleKey = (typeof MODULE_KEYS)[number];

export type LicenceStatus = "none" | "active" | "grace" | "read_only";

/** One module of `GET /me/entitlements`. */
export type ModuleEntitlement = {
  key: ModuleKey;
  licensed: boolean;
  /** Licensed, or a dropped module whose existing data stays readable. */
  readable: boolean;
  seated: boolean;
  needs_seat: boolean;
};

/** The body of `GET /me/entitlements` (backend `licensing/router.py`, `MeEntitlementsView`). */
export type Entitlements = {
  status: LicenceStatus;
  days_left: number | null;
  ends_on: string | null;
  grace_ends_on: string | null;
  read_only: boolean;
  seat_mode: "pooled" | "per_module" | null;
  dev_licence: boolean;
  is_admin: boolean;
  /** The platform owner: the menu shows only the platform console (ruling F23). */
  is_platform_owner: boolean;
  /** Cost figures (budget, actual cost, earned-value money) are shown: false for a viewer. */
  sees_cost: boolean;
  modules: ModuleEntitlement[];
};

/** 403 codes of a licence denial; each has a localised sentence under `documents.errors.codes`. */
export const LICENCE_ERROR_CODES = [
  "module_not_licensed",
  "no_seat",
  "licence_expired_read_only",
] as const;

const LICENCE_CODES: readonly string[] = LICENCE_ERROR_CODES;

/** The code is a licence denial (also the code a skipped job carries). */
export function isLicenceCode(code: string | null | undefined): boolean {
  return !!code && LICENCE_CODES.includes(code);
}

export function fetchEntitlements(): Promise<Entitlements> {
  return request<Entitlements>("/me/entitlements");
}

function moduleOf(ent: Entitlements | null, module: ModuleKey): ModuleEntitlement | undefined {
  return ent?.modules.find((m) => m.key === module);
}

/** Cost figures may be shown to this user; false while the entitlements load. */
export function seesCost(ent: Entitlements | null): boolean {
  return ent?.sees_cost === true;
}

/** The module's existing data may be read (licensed, or dropped but kept readable). */
export function isReadable(ent: Entitlements | null, module: ModuleKey): boolean {
  return moduleOf(ent, module)?.readable ?? false;
}

/**
 * Writes in a module: licensed, not read-only, and no missing seat. A UI hint only: a viewer
 * has no seat to need, so callers combine this with the role check.
 */
export function canWrite(ent: Entitlements | null, module: ModuleKey): boolean {
  const m = moduleOf(ent, module);
  return !!ent && !!m && m.licensed && !ent.read_only && !m.needs_seat;
}

/** Writes in Core (documents, projects, contracts): only read-only stops them. */
export function canWriteCore(ent: Entitlements | null): boolean {
  return !!ent && !ent.read_only;
}

/**
 * Mark sent (and its signed copy) stays open while read-only and after notices is dropped, but
 * it still needs the seat (the backend lifts only the licence-state checks).
 */
export function canMarkSent(ent: Entitlements | null): boolean {
  return moduleOf(ent, "notices_claims")?.seated ?? false;
}
