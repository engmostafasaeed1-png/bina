import { request } from "@/lib/api";
import { OVERVIEW_PREFIX, written } from "@/lib/cache";
import type { LicenceStatus, ModuleKey } from "@/lib/entitlements";
import { formatDual, formatDualTimestamp, type DualLocale } from "@/lib/hijri";

/** One licence (backend `licensing/router.py`, `LicenceView`). */
export type LicenceView = {
  licence_id: string;
  customer_name: string;
  edition: "saas" | "on_premise" | string;
  seat_mode: "pooled" | "per_module" | string;
  /** Module keys the licence includes. */
  modules: string[];
  /** Pooled: the shared count. Per module: the seats of each module. */
  seats: number | Record<string, number> | null;
  starts_on: string;
  ends_on: string;
  grace_days: number;
  issued_at: string;
  notes: string;
  accepted_at: string;
  warnings: string[];
};

export type LicenceStatusView = {
  status: LicenceStatus;
  days_left: number | null;
  grace_ends_on: string | null;
  current: LicenceView | null;
  pending: LicenceView[];
  history: LicenceView[];
  dev_licence: boolean;
};

/** `pooled`, or a module key. */
export type SeatKey = ModuleKey | "pooled";

export type SeatUsage = { seat_key: SeatKey; used: number; allowed: number; over_by: number };

export type SeatUser = {
  user_id: string;
  name: string;
  email: string;
  roles: string[];
  /** False for a viewer: they read everything without a seat. */
  needs_seat: boolean;
  seats: SeatKey[];
  /** False for a seat holder who has left the company. */
  in_directory: boolean;
};

export type SeatsView = {
  seat_mode: "pooled" | "per_module" | null;
  usage: SeatUsage[];
  users: SeatUser[];
};

/** 422 codes of a refused licence upload; each has a sentence under `licence.admin.refusals`. */
export const UPLOAD_REFUSAL_CODES = [
  "not_a_licence",
  "bad_signature",
  "untrusted_key",
  "wrong_tenant",
  "wrong_edition",
  "not_newer",
  "invalid_payload",
  "duplicate_licence_id",
  "too_large",
  "length_required",
] as const;

/** Codes of a refused seat change or an unreadable directory (`licence.admin.errors`). */
export const SEAT_ERROR_CODES = [
  "directory_unavailable",
  "module_not_licensed",
  "seat_limit_reached",
  "wrong_seat_mode",
  "unknown_user",
  "viewer_needs_no_seat",
] as const;

export function getLicence(): Promise<LicenceStatusView> {
  return request<LicenceStatusView>("/licence");
}

export function uploadLicence(file: File): Promise<LicenceView> {
  const form = new FormData();
  form.set("file", file);
  return written(request<LicenceView>("/licence", { method: "POST", body: form }), OVERVIEW_PREFIX);
}

export function getSeats(): Promise<SeatsView> {
  return request<SeatsView>("/licence/seats");
}

function seatPath(userId: string, seatKey: SeatKey): string {
  return `/licence/seats/${encodeURIComponent(userId)}/${encodeURIComponent(seatKey)}`;
}

export function assignSeat(userId: string, seatKey: SeatKey): Promise<void> {
  return request<void>(seatPath(userId, seatKey), { method: "PUT" });
}

export function freeSeat(userId: string, seatKey: SeatKey): Promise<void> {
  return request<void>(seatPath(userId, seatKey), { method: "DELETE" });
}

/** A licence date in both calendars; the plain ISO date when it is outside the Hijri table. */
export function licenceDate(isoDate: string, locale: DualLocale): string {
  try {
    return formatDual(isoDate, locale);
  } catch {
    return isoDate;
  }
}

/** The day a licence was uploaded, in both calendars; the raw timestamp if it can't be read. */
export function formatUploadDay(timestamp: string, locale: DualLocale): string {
  try {
    return formatDualTimestamp(timestamp, locale);
  } catch {
    return timestamp;
  }
}
